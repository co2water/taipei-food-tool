"""門牌座標：地圖（OSM）沒收錄的店，用食記寫的地址查出位置。

data/doors.json 只存食記與店名對照寫到的門牌，來源是縣市政府公開的門牌坐標資料，
沒有公開或下載不到的縣市用 OSM 的門牌點。兩者都查不到的門牌，用警政署交通事故資料（「某路 42 號前」和座標）推估，
宜蘭縣另加觀光署旅館民宿的地址與座標。
重新整理時先把各縣市的檔案下載到一個資料夾：

    python -m pipeline.doors 資料夾

檔名開頭是 cities.py 的城市代碼（taipei.csv、tainan-1.csv、keelung.osm.json、yilan-hotel.tour.json）；
事故資料是全國一年一檔，開頭寫 taiwan（taiwan-112.crash.zip），直接放下載的原檔。
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import statistics
import sys
import unicodedata
import zipfile
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

from . import addresses, geo, matching
from .cities import CITIES, city_of

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "doors.json"
# 查不到這一號時，用同一條路（同巷弄）的門牌推估：同一號的其他「之幾」，或同一側（單雙號相同）相差 10 號以內最近的。
# 同一側相差 20 號以內的其他門牌也要在 150 公尺內，才算可靠
NEAR_NUMBERS, _AGREE_NUMBERS, _AGREE_M = 10, 20, 150
_SPREAD_M = 150  # 同一個門牌有好幾個點又相隔很遠：同名的路，不採用
# 事故地點：「中山路四段383號前0.0公尺」。燈桿、電桿的編號不是門牌，「對面」和離門牌超過 20 公尺的不用
_CRASH, _CRASH_AWAY = re.compile(r"(.*?\d(?:之\d+)?號(?:之\d+)?)(.*)"), re.compile(r"(\d+(?:\.\d+)?)\s*公尺")
_CRASH_SKIP, _CRASH_M = re.compile("對面|桿|燈"), 20
_SAME_M = 50
_LOOSE_AGREE = 0.7  # 最近的點可以差到 _AGREE_NUMBERS 號。旅館自填與事故現場的座標難免有錯：附近至少兩個不同的點、而且七成以上吻合才採用


def load(path=PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def find(points, district, address):
    """回傳 (緯度, 經度, 是否由附近門牌推估)；查不到回 None。"""
    key = addresses.door_key(address)
    found = points.get(district, {}).get(key) if key else None
    return (found[0], found[1], len(found) > 2) if found else None


def to_wgs84(x, y):
    """TWD97 二度分帶（中央經線 121 度）轉經緯度，誤差遠小於一公尺。"""
    a, f, k0 = 6378137.0, 1 / 298.257222101, 0.9999
    e2 = f * (2 - f)
    ep2, e1 = e2 / (1 - e2), (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    mu = y / k0 / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    p = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
         + 151 * e1 ** 3 / 96 * math.sin(6 * mu))
    c, t = ep2 * math.cos(p) ** 2, math.tan(p) ** 2
    n = a / math.sqrt(1 - e2 * math.sin(p) ** 2)
    r = a * (1 - e2) / (1 - e2 * math.sin(p) ** 2) ** 1.5
    d = (x - 250000) / (n * k0)
    lat = p - n * math.tan(p) / r * (d ** 2 / 2 - (5 + 3 * t + 10 * c - 4 * c ** 2 - 9 * ep2) * d ** 4 / 24)
    lng = (d - (1 + 2 * t + c) * d ** 3 / 6 + (5 - 2 * c + 28 * t - 3 * c ** 2 + 8 * ep2 + 24 * t ** 2) * d ** 5 / 120) / math.cos(p)
    return round(math.degrees(lat), 5), round(121 + math.degrees(lng), 5)


def _rows(path, city):
    """各縣市的檔案都是「…街路段、地區、巷、弄、號、橫座標、縱座標」，只差欄名。逐列給 (街路段, 巷弄號, x, y)。"""
    if path.name.endswith(".osm.json"):
        for e in json.loads(path.read_text(encoding="utf-8")):
            at, tags = e.get("center") or e, e["tags"]
            street, number = tags.get("addr:street") or "", tags["addr:housenumber"]
            if not re.search("[路街道]", street):  # 離島的門牌寫聚落或村里，要連縣市鄉鎮才認得出來
                street = "".join(tags.get(f"addr:{k}", "") for k in ("city", "district")) + (street or tags.get("addr:place") or "")
            number = number if "號" in number else number + "號"
            if tags.get("addr:unit") and not tags.get("addr:floor") and not re.search("[之-]", number):
                number += f"之{tags['addr:unit']}"
            yield street, number, at["lng"] if "lng" in at else at["lon"], at["lat"]
        return
    if path.name.endswith(".tour.json"):  # 觀光署的旅館民宿、景點、餐飲清單
        for item in next(v for v in json.loads(path.read_text(encoding="utf-8-sig")).values() if isinstance(v, list)):
            at = item.get("PostalAddress") or {}
            if at.get("StreetAddress"):
                yield at["StreetAddress"], "", item.get("PositionLon"), item.get("PositionLat")
        return
    if path.name.endswith(".crash.zip"):
        yield from _crashes(path, city)
        return
    if path.suffix == ".json":
        rows = [list(r.values()) for r in json.loads(path.read_text(encoding="utf-8-sig"))]
    else:
        raw = path.open("rb").read(4096)
        encoding = "utf-8-sig"
        try:
            raw[:raw.rfind(b"\n") + 1].decode(encoding)
        except UnicodeDecodeError:
            encoding = "cp950"
        rows = csv.reader(path.open(encoding=encoding, errors="replace", newline=""))
    for row in rows:
        if len(row) < 7:
            continue
        x, y = row[-2:]
        yield row[-7] or row[-6], "".join(str(v or "") for v in row[-5:-2]), x, y


def _crashes(path, city):
    """警政署的傷亡道路交通事故資料（全國一年一檔）：只取寫了門牌的地點；city 是 None 時全國都取。"""
    counties = tuple(n.replace("臺", "台") for c in ([city] if city else CITIES) for n in CITIES[c]["osm_names"])
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.lower().endswith(".csv"):
                continue
            with archive.open(name) as raw:
                rows = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace", newline=""))
                head = next(rows, [])
                if not {"發生地點", "經度", "緯度"} <= set(head):
                    continue
                at, x, y = (head.index(k) for k in ("發生地點", "經度", "緯度"))
                for row in rows:
                    if len(row) <= max(at, x, y) or not row[at].replace("臺", "台").startswith(counties) or _CRASH_SKIP.search(row[at]):
                        continue
                    match = _CRASH.match(unicodedata.normalize("NFKC", row[at]))
                    if match and all(float(m) <= _CRASH_M for m in _CRASH_AWAY.findall(match[2])):
                        yield match[1], "", row[x], row[y]


def _number(key):
    """門牌 key 的 (號, 之幾)；沒有之幾是 0。"""
    number, _, sub = key.rpartition("|")[2].partition("-")
    return int(number), int(sub or 0)


def _rural(key):
    """沒有路名的門牌：號碼不照順序排，不能用附近的號碼推。"""
    return key.split("|")[0][-1] not in "路街道"


def _scan(job):
    """一個檔案裡，和要找的門牌同路同巷弄的點：{(路段巷弄): [(號, 之幾, 緯度, 經度, 是否來自旅館清單或事故資料, 地址寫的行政區)]}。"""
    path, lanes, city = job
    roads = {lane.split("|")[0] for lane in lanes}
    seen, found, loose = {}, {}, path.name.endswith((".tour.json", ".crash.zip"))
    for street, rest, x, y in _rows(path, city):
        if street not in seen:
            plain = unicodedata.normalize("NFKC", str(street or "")).replace("臺", "台").strip()
            plain = addresses.fix_spots(plain)
            seen[street] = plain if any(road in plain for road in roads) else None
        if not seen[street]:
            continue
        rest = unicodedata.normalize("NFKC", rest)
        key = addresses.door_key(seen[street] + rest)
        if not key or key.rpartition("|")[0] not in lanes:
            continue
        try:
            x, y = float(x), float(y)
        except (TypeError, ValueError):
            continue
        lat, lng = (y, x) if x < 180 else to_wgs84(x, y)
        found.setdefault(key.rpartition("|")[0], []).append((*_number(key), lat, lng, loose, addresses.place_in(seen[street]) if loose else None))
    return found


def _pick(spots):
    """同一門牌的幾個點取中間；相隔太遠回 None。"""
    lat, lng = statistics.median(s[2] for s in spots), statistics.median(s[3] for s in spots)
    if any(matching.haversine_m(lat, lng, s[2], s[3]) > _SPREAD_M for s in spots):
        return None
    return round(lat, 5), round(lng, 5)


def _estimate(spots, number):
    """用同號的其他「之幾」或同一側最近的門牌推估；附近沒有另一個位置吻合的門牌就回 None。"""
    side = [s for s in spots if (s[0] - number) % 2 == 0 and abs(s[0] - number) <= _AGREE_NUMBERS]
    gap = min((abs(s[0] - number) for s in side), default=99)
    if gap > NEAR_NUMBERS:
        return None
    near = [s for s in side if abs(s[0] - number) == gap]
    at, others = _pick(near), [s for s in side if s[0] != near[0][0]]
    if not at or not others or any(matching.haversine_m(*at, s[2], s[3]) > _AGREE_M for s in others):
        return None
    return at


def _estimate_loose(spots, key):
    """加上旅館清單和事故資料的推估：同一側最近的點取中間，容許少數座標記錯。

    同一側推不出來時也看對面，但前後的號碼都要有，才不會差到另一段路去。
    「之幾」只用同一號的點；沒有路名的鄉下門牌不照順序排，要之幾也相同（用附近號碼推，兩三成會差超過 150 公尺），
    同一個門牌有兩個以上的點而且都在 50 公尺內就採用，不看附近。
    """
    (number, sub), rural = _number(key), _rural(key)
    around = {s[:4] for s in spots if abs(s[0] - number) <= _AGREE_NUMBERS}  # 一起事故的每個當事人各一列，只算一次
    same = {s[2:] for s in around if s[:2] == (number, sub)}
    if rural and len(same) > 1:
        lat, lng = (statistics.median(axis) for axis in zip(*same))
        if all(matching.haversine_m(lat, lng, *at) <= _SAME_M for at in same):
            return round(lat, 5), round(lng, 5)
    sides = [{s for s in around if (s[0] - number) % 2 == 0}]
    if any(s[0] <= number for s in around) and any(s[0] >= number for s in around):
        sides.append(around)
    for side in filter(None, sides):
        gap = min(abs(s[0] - number) for s in side)
        near = [s for s in side if (s[:2] == (number, sub) if rural else abs(s[0] - number) == gap)]
        if not near or (sub and gap):
            continue
        lat, lng = statistics.median(s[2] for s in near), statistics.median(s[3] for s in near)
        agree = {s[2:] for s in side if matching.haversine_m(lat, lng, s[2], s[3]) <= _AGREE_M}
        if len(agree) >= max(2, _LOOSE_AGREE * len({s[2:] for s in side})):
            return round(lat, 5), round(lng, 5)
    return None


def collect(folder, wanted):
    """wanted 是 {行政區: {門牌 key}}；回傳 {行政區: {門牌 key: [緯度, 經度(, 1)]}}，第三個值表示由附近門牌推估。"""
    lanes = {}
    for district, keys in wanted.items():
        lanes.setdefault(city_of(district), set()).update(k.rpartition("|")[0] for k in keys)
    files = [p for p in sorted(Path(folder).iterdir()) if p.name.endswith((".csv", ".json", ".crash.zip"))]
    jobs = [(p, lanes[c], c) for p in files for c in CITIES if re.match(rf"{c}(?![a-z_])", p.name) and c in lanes]
    jobs += [(p, set().union(*lanes.values()), None) for p in files if p.name.startswith("taiwan")]
    locator, by_lane = geo.DistrictLocator.load(), {}
    with ProcessPoolExecutor(6) as pool:
        for (path, _, city), found in zip(jobs, pool.map(_scan, jobs)):
            print(f"{path.name}：{sum(map(len, found.values()))} 個門牌", file=sys.stderr)
            for lane, spots in found.items():
                for spot in spots:
                    district = locator.locate(spot[2], spot[3])
                    # 旅館清單和事故資料是全國的，不能動到別的縣市；地址寫的行政區和座標對不上的不用
                    if district in wanted and city_of(district) == (city or city_of(district)) and spot[5] in (None, district):
                        by_lane.setdefault((district, lane), []).append(spot)
    points = {}
    for district, keys in wanted.items():
        for key in sorted(keys):
            lane, _, number = key.rpartition("|")
            spots = by_lane.get((district, lane), [])
            doors, number = [s for s in spots if not s[4]], _number(number)[0]
            same = [s for s in doors if s[:2] == _number(key)]
            # 旅館清單和事故資料只在門牌資料查不到也推不出來時用，一律算推估
            at = _pick(same) if same else (None if _rural(key) else _estimate(doors, number)) or (_estimate_loose(spots, key) if len(doors) < len(spots) else None)
            if at:
                points.setdefault(district, {})[key] = list(at) if same else [*at, 1]
    return points


def wanted_from(payload, listed):
    """近一年食記和店名對照寫到的所有門牌。"""
    wanted = {}
    pairs = [(p.get("district"), p.get("address")) for p in payload["latest_posts"]]
    pairs += [(d, i.get("address")) for d, items in listed.items() for i in items]
    for district, address in pairs:
        key = addresses.door_key(address)
        if key and city_of(district):
            wanted.setdefault(district, set()).add(key)
    return wanted


def main(argv=None):
    from . import recommend
    folder = (argv or sys.argv[1:])[0]
    payload = json.loads((ROOT / "site" / "data" / "restaurants.json").read_text(encoding="utf-8"))
    wanted = wanted_from(payload, recommend.load()["districts"])
    points = collect(folder, wanted)
    data = load()
    data["meta"]["updated_at"] = date.today().isoformat()
    for district, keys in points.items():  # 舊的留著：這次的檔案可能不齊
        kept = data["points"].setdefault(district, {})
        kept.update({k: v for k, v in keys.items() if len(v) == 2 or len(kept.get(k, ())) != 2})  # 推估的不蓋掉真正的門牌
    lines = [f'    {json.dumps(d, ensure_ascii=False)}: {json.dumps(dict(sorted(k.items())), ensure_ascii=False)}' for d, k in sorted(data["points"].items())]
    PATH.write_text('{\n  "meta": ' + json.dumps(data["meta"], ensure_ascii=False, indent=2).replace("\n", "\n  ")
                    + ',\n  "points": {\n' + ",\n".join(lines) + "\n  }\n}\n", encoding="utf-8", newline="\n")
    print(f"要找 {sum(map(len, wanted.values()))} 個門牌，找到 {sum(map(len, points.values()))} 個"
          f"（其中 {sum(len(v) > 2 for k in points.values() for v in k.values())} 個由附近門牌推估）", file=sys.stderr)


if __name__ == "__main__":
    main()
