"""用「店名出現在標題裡」加上地址、電話或行政區，把文章對到店家。

與 matching.py 相反的方向：matching 先從標題猜店名再找店；這裡拿現有店名去標題裡找，
不受標題格式影響，但必須有地點佐證才算數。寧可漏配，不要掛錯店。
"""
from __future__ import annotations

import re

from . import addresses, matching
from .cities import CITIES, CITY_ALT, PLACE_ALT, SAFE_SHORT, city_of, resolve_match
from .extract import MARKETING_WORDS

_SPLIT_RE = re.compile(r"[\s\[\]【】「」『』《》〈〉()（）|｜,，.。、!！?？~～:：;；\-–—_/／&＆+＋“”\"◆★♡》《]+")
_BRANCH_IN_TITLE_RE = re.compile(r"([一-鿿A-Za-z0-9]{1,6})(?:門市|分店|店)")
_NOT_BRANCH_RE = re.compile("(?:%s)$" % "|".join(matching.fold(w) for w in (
    "老", "名", "本", "愛", "專賣", "便當", "連鎖", "熱炒", "小吃", "早餐", "飲料", "麵", "飯", "鍋", "人氣")))
SAME_PLACE_M = matching.SAME_PLACE_M
# OSM 上真的有店叫「古早味」「超好吃」，但在標題裡幾乎都是形容詞
_NOT_NAMES = {matching.fold(w) for w in MARKETING_WORDS + (
    "古早味", "預約制", "老麵店", "無菜單", "鴨血豆腐", "臭豆腐", "銅板美食", "下午茶", "宵夜", "手工",
    "隱藏版", "老字號", "必比登", "米其林", "高cp值", "家常菜", "好滋味", "好味道", "烏石港", "南方澳", "深夜食堂")}
_AREA_RE = re.compile("(?:夜市|市場|商圈|美食街|老街|漁市|漁港)$")  # 標題提到夜市多半是在講位置，不是在寫夜市
_CHAIN_SHOPS = 5  # 全部資料裡同名達到這個數目，就當成連鎖店
_STREET_SPAN, _STREET_FAR_M = 100, 1000  # 門牌相差 100 號以內的店都在 1 公里外，就不是同一個地方
_SEP = r"[\s\-—–。．.・|｜/／]"
_DISTRICT_IN_TITLE_RE = re.compile(rf"(?P<city>{CITY_ALT}){_SEP}*(?:{PLACE_ALT})(?P<sep>{_SEP}|$)?")


def district_in_title(title):
    """「某某店 台北大同 …」→「大同區」、「水哥港點 新竹北區」→「新竹北區」。"""
    for match in _DISTRICT_IN_TITLE_RE.finditer(title or ""):
        district = resolve_match(match["city"], match, match["sep"] is not None)
        if district:
            return district
    return None


def _core(name):
    return matching.normalize_name(name)


def _road(street):
    """門牌 key 拆成（路與段, 號碼）；巷弄裡的店以巷口的號碼算。"""
    if not street:
        return None, None
    road, section, lane, _alley, number = street.split("|")
    number = re.match(r"\d+", lane or number)
    return ((road, section), int(number.group())) if number else (None, None)


def _segments(title):
    """標題前兩個有內容的段落，並去掉開頭的地名（「台北大安鼎泰豐」→「鼎泰豐」）。

    店名幾乎都在最前面；更後面的段落是菜名與形容詞，拿來配對容易誤中。
    """
    segments, counted = [], 0
    for raw in _SPLIT_RE.split(title or ""):
        segment = matching.fold(raw)
        if not segment or matching.is_generic(segment):  # 整段只是地名或料理名
            continue
        counted += 1
        if counted > 2:
            break
        while segment:
            segments.append(segment)
            place = matching.leading_place(segment)
            if not place or place == segment:
                break
            segment = segment[len(place):]
    return segments


def _first_district(title, city):
    """標題裡最早提到的、屬於這個市的行政區（只看不易誤會的短稱）。"""
    found = [(title.find(short), district) for short, district in SAFE_SHORT.items()
             if city_of(district) == city and short in (title or "")]
    return min(found)[1] if found else None


class Locator:
    def __init__(self, restaurants, listed=None):
        """listed 是 data/recommend.json 的 {行政區: [店名對照]}，店名寫法和地圖不同的靠它認。"""
        self.by_phone, self.by_street, self.by_gram = {}, {}, {}
        self.cores, self.same_name, self.on_street = {}, {}, {}
        for r in restaurants:
            road, number = _road(addresses.street_key(r.get("address")))
            if road and r.get("lat") is not None:
                self.on_street.setdefault((r.get("district"), road), []).append((number, r))
            core = _core(r.get("name"))
            if len(core) < 2 or matching.is_generic(core) or _AREA_RE.search(core):
                continue
            self.cores[id(r)] = core
            self.same_name[core] = self.same_name.get(core, 0) + 1
            for phone in addresses.find_phones(r.get("phone")):
                self.by_phone.setdefault(phone, []).append(r)
            street = addresses.street_key(r.get("address"))
            if street:
                self.by_street.setdefault(street, []).append(r)
            if core not in _NOT_NAMES:  # 形容詞般的店名只靠電話或門牌配對
                self.by_gram.setdefault(core[:2], []).append(r)
        by_id = {r.get("id"): r for r in restaurants} if listed else {}
        by_id[None] = None  # id 寫 null：地圖上的同名店是別的分店
        self.listed = [(district, [matching.fold(w) for w in item.get("match", [item["name"]])], by_id[item["id"]])
                       for district, items in (listed or {}).items() for item in items if "id" in item and item["id"] in by_id]

    def _far_from(self, address, shop):
        """文章的門牌在同一條路上有號碼相近的店，但都離這家店很遠：是同名的另一家。"""
        road, number = _road(addresses.street_key(address))
        near = sorted((abs(n - number), i) for i, (n, r) in enumerate(self.on_street.get((shop.get("district"), road), ()))
                      if abs(n - number) <= _STREET_SPAN and r is not shop) if road else []
        spots = [self.on_street[shop.get("district"), road][i][1] for _, i in near[:3]]
        distances = [matching.haversine_m(shop.get("lat"), shop.get("lng"), r["lat"], r["lng"]) for r in spots]
        return bool(distances) and all(d is not None and d > _STREET_FAR_M for d in distances)

    def _named(self, title):
        """店名出現在某段開頭的店，只留最長的店名（避免「春水堂」配到「春水」）。"""
        hits, best = [], 0
        for segment in _segments(title):
            for r in self.by_gram.get(segment[:2], ()):
                core = self.cores[id(r)]
                if segment == core or (segment.startswith(core) and _plausible_tail(core, segment[len(core):])):
                    hits.append((len(core), r))
                    best = max(best, len(core))
        unique = {}
        for length, r in hits:
            if length == best:
                unique[id(r)] = r
        return list(unique.values())

    def find(self, item):
        """回傳 (店家, 信心, 依據)；無法確定回 (None, 0.0, 原因)。"""
        title = matching.fold(re.sub(_SPLIT_RE, "", item.get("title") or ""))
        district = item.get("district") or district_in_title(item.get("title"))
        city = city_of(district) or (item.get("scope") if item.get("scope") in CITIES else None)
        # 1. 電話或門牌相同，且標題裡有店名（門牌 key 不含市區，每個市都有中山路，要再比區）
        for found, confidence, rule in (
                (self.by_phone.get(item.get("phone")), 0.99, "phone"),
                (self.by_street.get(addresses.street_key(item.get("address"))), 0.98, "address")):
            named = [r for r in found or () if self.cores[id(r)] in title
                     and not matching.only_compared(self.cores[id(r)], title)
                     and (rule == "phone" or not city or r.get("district") in (None, district)
                          or not district and city_of(r["district"]) == city)]
            if named:
                longest = max(len(self.cores[id(r)]) for r in named)
                named = [r for r in named if len(self.cores[id(r)]) == longest]
                if _one_place(named):
                    return named[0], confidence, rule
        for place, words, shop in self.listed:
            if (district == place or not district and city == city_of(place)) and any(
                    w in title and not matching.only_compared(w, title) for w in words):
                return (shop, 0.96, "listed") if shop else (None, 0.0, "listed_elsewhere")
        # 2. 標題段開頭就是店名，再用行政區與分店名縮小
        named = self._named(item.get("title"))
        if not named:
            return None, 0.0, "name_not_found"
        if city and not district:  # 只知道是哪個市：另一個市的同名店不算
            named = [r for r in named if city_of(r.get("district")) in (None, city)]
            if not named:
                return None, 0.0, "city_mismatch"
        if district:
            named = [r for r in named if r.get("district") == district]
            if not named:
                return None, 0.0, "district_mismatch"
        branches = [matching.fold(b) for b in _BRANCH_IN_TITLE_RE.findall(item.get("title") or "")]
        if len(named) > 1 and branches:
            same = [r for r in named if r.get("branch") and any(
                b.endswith(matching.fold(r["branch"]).removesuffix("店")) for b in branches)]
            named = same or named
        # 標題和店家都寫了分店卻不同：同區的另一家（「老店」「便當店」之類不是分店名）
        ours = matching.fold(named[0].get("branch") or "").removesuffix("店")
        real = [b for b in branches if matching.has_place(b) and not _NOT_BRANCH_RE.search(b)]
        if ours and real and not any(ours in b or b in ours or b[-2:] == ours[-2:] for b in real):
            return None, 0.0, "branch_mismatch"
        if not _one_place(named):
            return None, 0.0, "ambiguous_branch"
        if district:
            # 兩邊都有門牌卻不同：同區另一家分店，或店已搬遷
            ours, theirs = addresses.street_key(named[0].get("address")), addresses.street_key(item.get("address"))
            if ours and theirs and ours != theirs:
                return None, 0.0, "address_mismatch"
            # 連鎖店在同一區常不只一家，地圖上那家又沒有門牌或分店名可以核對
            if theirs and not ours and not named[0].get("branch") and self.same_name[self.cores[id(named[0])]] >= _CHAIN_SHOPS:
                return None, 0.0, "chain_unconfirmed"
            if theirs and not ours and self._far_from(item.get("address"), named[0]):
                return None, 0.0, "far_from_address"
            return named[0], 0.95, "name_district"
        mentioned = _first_district(item.get("title"), city_of(named[0].get("district")))
        if mentioned and mentioned != named[0].get("district"):  # 「楠梓也能吃到…」是另一家分店
            return None, 0.0, "district_mismatch"
        if len(self.cores[id(named[0])]) >= 4 and not branches and not named[0].get("chain"):
            return named[0], 0.93, "unique_name"
        return None, 0.0, "insufficient_evidence"


def _plausible_tail(core, tail):
    """店名後面接的字是否像同一家店：分店、料理或店型；店名夠長時不限。"""
    return len(core) >= 4 or len(core) == 3 and (
        matching.is_generic(tail) or tail.endswith("店") or bool(matching.leading_place(tail)))


def _one_place(restaurants):
    first = restaurants[0]
    for other in restaurants[1:]:
        distance = matching.haversine_m(first.get("lat"), first.get("lng"), other.get("lat"), other.get("lng"))
        if distance is None or distance > SAME_PLACE_M:
            return False
    return True
