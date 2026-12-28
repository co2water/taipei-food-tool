"""門牌座標：地圖（OSM）沒收錄的店，用食記寫的地址查出位置。

data/doors.json 只存食記與店名對照寫到的門牌，來源是縣市政府公開的門牌坐標資料，
沒有公開或下載不到的縣市用 OSM 的門牌點，兩者都缺的宜蘭縣用觀光署旅館民宿的地址與座標推估。
重新整理時先把各縣市的檔案下載到一個資料夾：

    python -m pipeline.doors 資料夾

檔名開頭是 cities.py 的城市代碼（taipei.csv、tainan-1.csv、keelung.osm.json、yilan-hotel.tour.json）。
"""
from __future__ import annotations

import csv
import json
import math
import re
import statistics
import sys
import unicodedata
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


def _rows(path):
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
        yield row[-7], "".join(str(v or "") for v in row[-5:-2]), x, y


def _number(key):
    """門牌 key 的 (號, 之幾)；沒有之幾是 0。"""
    number, _, sub = key.rpartition("|")[2].partition("-")
    return int(number), int(sub or 0)


def _scan(job):
    """一個檔案裡，和要找的門牌同路同巷弄的點：{(路段巷弄): [(號, 之幾, 緯度, 經度, 是否業者自填)]}。"""
    path, lanes = job
    roads = {lane.split("|")[0] for lane in lanes}
    seen, found, loose = {}, {}, path.name.endswith(".tour.json")
    for street, rest, x, y in _rows(path):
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
        found.setdefault(key.rpartition("|")[0], []).append((*_number(key), lat, lng, loose))
    return path.name, found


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


def collect(folder, wanted):
    """wanted 是 {行政區: {門牌 key}}；回傳 {行政區: {門牌 key: [緯度, 經度(, 1)]}}，第三個值表示由附近門牌推估。"""
    lanes = {}
    for district, keys in wanted.items():
        lanes.setdefault(city_of(district), set()).update(k.rpartition("|")[0] for k in keys)
    jobs = [(p, lanes[c]) for p in sorted(Path(folder).iterdir()) for c in CITIES
            if re.match(rf"{c}(?![a-z_])", p.name) and c in lanes and p.suffix in (".csv", ".json")]
    locator, by_lane = geo.DistrictLocator.load(), {}
    with ProcessPoolExecutor(6) as pool:
        for name, found in pool.map(_scan, jobs):
            print(f"{name}：{sum(map(len, found.values()))} 個門牌", file=sys.stderr)
            for lane, spots in found.items():
                for spot in spots:
                    district = locator.locate(spot[2], spot[3])
                    if district in wanted:
                        by_lane.setdefault((district, lane), []).append(spot)
    points = {}
    for district, keys in wanted.items():
        for key in sorted(keys):
            lane, _, number = key.rpartition("|")
            spots = by_lane.get((district, lane), [])
            spots = [s for s in spots if not s[4]] or spots  # 業者自己填的座標只在沒有門牌資料時用，一律算推估
            same = [s for s in spots if s[:2] == _number(key) and not s[4]]
            at = _pick(same) if same else _estimate(spots, int(number.partition("-")[0]))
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
        data["points"].setdefault(district, {}).update(keys)
    lines = [f'    {json.dumps(d, ensure_ascii=False)}: {json.dumps(dict(sorted(k.items())), ensure_ascii=False)}' for d, k in sorted(data["points"].items())]
    PATH.write_text('{\n  "meta": ' + json.dumps(data["meta"], ensure_ascii=False, indent=2).replace("\n", "\n  ")
                    + ',\n  "points": {\n' + ",\n".join(lines) + "\n  }\n}\n", encoding="utf-8", newline="\n")
    print(f"要找 {sum(map(len, wanted.values()))} 個門牌，找到 {sum(map(len, points.values()))} 個"
          f"（其中 {sum(len(v) > 2 for k in points.values() for v in k.values())} 個由附近門牌推估）", file=sys.stderr)


if __name__ == "__main__":
    main()
