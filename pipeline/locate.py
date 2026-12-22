"""用「店名出現在標題裡」加上地址、電話或行政區，把文章對到店家。

與 matching.py 相反的方向：matching 先從標題猜店名再找店；這裡拿現有店名去標題裡找，
不受標題格式影響，但必須有地點佐證才算數。寧可漏配，不要掛錯店。
"""
from __future__ import annotations

import re

from . import addresses, matching
from .cities import AMBIGUOUS_SHORT, city_of
from .extract import CITY_PREFIX, DISTRICT_SHORT, MARKETING_WORDS

_SPLIT_RE = re.compile(r"[\s\[\]【】「」『』《》〈〉()（）|｜,，.。、!！?？~～:：;；\-–—_/／&＆+＋“”\"◆★♡》《]+")
_BRANCH_IN_TITLE_RE = re.compile(r"([一-鿿A-Za-z0-9]{1,6})(?:門市|分店|店)")
SAME_PLACE_M = matching.SAME_PLACE_M
# OSM 上真的有店叫「古早味」「超好吃」，但在標題裡幾乎都是形容詞
_NOT_NAMES = {matching.fold(w) for w in MARKETING_WORDS + (
    "古早味", "預約制", "老麵店", "無菜單", "鴨血豆腐", "臭豆腐", "銅板美食", "下午茶", "宵夜", "手工",
    "隱藏版", "老字號", "必比登", "米其林", "高cp值", "家常菜", "好滋味", "好味道")}
_SEP = r"[\s\-—–。．.・|｜/／]"
_DISTRICT_IN_TITLE_RE = re.compile(r"([台臺]北市?(?!橋)|新北市?(?!投))%s*(%s)(區)?(%s|$)?" % (
    _SEP, "|".join(sorted(DISTRICT_SHORT, key=len, reverse=True)), _SEP))


def district_in_title(title):
    """「某某店 台北大同 …」→「大同區」、「醉餓漢堡 新北中和」→「中和區」。"""
    for match in _DISTRICT_IN_TITLE_RE.finditer(title or ""):
        district = DISTRICT_SHORT[match.group(2)]
        prefix = CITY_PREFIX[match.group(1)]
        # 「新北中山路」不是中山區；「台北新店」多半是「台北新開的店」；「台北永和豆漿」是店名
        if city_of(district) == prefix or prefix == "taipei" and (
                match.group(3) or match.group(4) is not None and match.group(2) not in AMBIGUOUS_SHORT):
            return district
    return None


def _core(name):
    return matching.normalize_name(name)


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


class Locator:
    def __init__(self, restaurants):
        self.by_phone, self.by_street, self.by_gram = {}, {}, {}
        self.cores = {}
        for r in restaurants:
            core = _core(r.get("name"))
            if len(core) < 2 or matching.is_generic(core):
                continue
            self.cores[id(r)] = core
            for phone in addresses.find_phones(r.get("phone")):
                self.by_phone.setdefault(phone, []).append(r)
            street = addresses.street_key(r.get("address"))
            if street:
                self.by_street.setdefault(street, []).append(r)
            if core not in _NOT_NAMES:  # 形容詞般的店名只靠電話或門牌配對
                self.by_gram.setdefault(core[:2], []).append(r)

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
        city = city_of(district) or (item.get("scope") if item.get("scope") in ("taipei", "new_taipei") else None)
        # 1. 電話或門牌相同，且標題裡有店名（門牌 key 不含市區，兩市都有中山路，要再比區）
        for found, confidence, rule in (
                (self.by_phone.get(item.get("phone")), 0.99, "phone"),
                (self.by_street.get(addresses.street_key(item.get("address"))), 0.98, "address")):
            named = [r for r in found or () if self.cores[id(r)] in title
                     and (rule == "phone" or not district or r.get("district") in (None, district))]
            if named:
                longest = max(len(self.cores[id(r)]) for r in named)
                named = [r for r in named if len(self.cores[id(r)]) == longest]
                if _one_place(named):
                    return named[0], confidence, rule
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
        if not _one_place(named):
            return None, 0.0, "ambiguous_branch"
        if district:
            # 兩邊都有門牌卻不同：同區另一家分店，或店已搬遷
            ours, theirs = addresses.street_key(named[0].get("address")), addresses.street_key(item.get("address"))
            if ours and theirs and ours != theirs:
                return None, 0.0, "address_mismatch"
            return named[0], 0.95, "name_district"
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
