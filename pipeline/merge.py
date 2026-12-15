"""OSM POI 與既有餐廳合併去重。

判定同一家：正規化店名相似 + 座標距離（預設 150m 內）或地址高度相似。
同名但距離遠視為不同分店，保留兩家。合併時人工策展（seed）欄位優先，
OSM 只補缺漏欄位，並記錄每欄位來源（provenance）與 osm_id。
"""
from __future__ import annotations

import copy
import difflib
import hashlib
import math
import re
import unicodedata

from . import matching
from .extract import TAIPEI_DISTRICTS

DEFAULT_MAX_DISTANCE_M = 150

CUISINE_MAP = {
    "japanese": "日式", "ramen": "拉麵", "sushi": "壽司", "udon": "烏龍麵",
    "soba": "蕎麥麵", "yakitori": "串燒", "yakiniku": "燒肉", "tempura": "天婦羅",
    "taiwanese": "台式", "chinese": "中式", "hotpot": "火鍋", "hot_pot": "火鍋",
    "beef_noodle": "牛肉麵", "dumpling": "餃子", "noodle": "麵食", "dim_sum": "港式飲茶",
    "korean": "韓式", "italian": "義式", "pizza": "披薩", "pasta": "義大利麵",
    "french": "法式", "american": "美式", "burger": "漢堡", "steak": "牛排",
    "thai": "泰式", "vietnamese": "越式", "indian": "印度", "mexican": "墨西哥",
    "cafe": "咖啡", "coffee_shop": "咖啡", "bakery": "烘焙", "dessert": "甜點",
    "ice_cream": "冰品", "bubble_tea": "手搖飲", "tea": "茶飲",
    "seafood": "海鮮", "vegetarian": "素食", "vegan": "素食",
    "breakfast": "早餐", "brunch": "早午餐", "barbecue": "燒烤", "bbq": "燒烤",
    "curry": "咖哩", "rice": "飯食", "sandwich": "三明治", "salad": "沙拉",
    "international": "異國料理", "regional": "地方料理", "asian": "亞洲料理",
    "western": "西式", "mediterranean": "地中海", "spanish": "西班牙",
    "turkish": "土耳其", "middle_eastern": "中東", "desserts": "甜點",
    "cake": "蛋糕", "donut": "甜甜圈", "fried_chicken": "炸雞", "chicken": "雞肉料理",
    "pork": "豬肉料理", "beef": "牛肉料理", "fish": "魚料理", "soup": "湯品",
    "dumplings": "餃子", "noodles": "麵食", "steak_house": "牛排",
    "beef_bowl": "丼飯", "teppanyaki": "鐵板燒", "cantonese": "港式",
    "juice": "果汁", "indonesian": "印尼", "malaysian": "馬來西亞", "german": "德式",
    "pancake": "鬆餅", "bento": "便當", "bistro": "餐酒館", "grill": "燒烤",
    "bagel": "貝果", "friture": "炸物", "fried_food": "炸物", "deli": "熟食",
    "oriental": "亞洲料理", "local": "地方料理", "diner": "美式", "shabu-shabu": "火鍋",
    "waffle": "鬆餅", "crepe": "可麗餅", "tapas": "西班牙", "tonkatsu": "豬排",
    "izakaya": "居酒屋", "congee": "粥品", "wonton": "餛飩", "tea_shop": "茶飲",
    "shanghai": "江浙", "sichuan": "川菜", "chocolate": "甜點", "chicken_rice": "雞肉飯",
    "snack": "小吃", "street_food": "小吃", "buffet": "吃到飽",
}

# 合併時 OSM 可補的欄位（seed 已有值則不覆蓋）
_FILL_FIELDS = ("district", "address", "lat", "lng", "phone", "website",
                "opening_hours", "branch", "place_id", "price_level",
                "osm_ref", "amenity", "chain")


def map_cuisine(cuisines):
    """OSM cuisine tag（英文）映射中文，未知值保留原文。"""
    mapped = []
    for cuisine in cuisines or []:
        zh = CUISINE_MAP.get(str(cuisine).strip().lower(), str(cuisine).strip())
        if zh and zh not in mapped:
            mapped.append(zh)
    return mapped


def district_from_address(address):
    """由地址抽行政區（須為台北市 12 區之一），抽不到回 None，不猜。"""
    if not address:
        return None
    for district in TAIPEI_DISTRICTS:
        if district in address:
            return district
    return None


def address_similarity(a, b):
    if not a or not b:
        return None
    return difflib.SequenceMatcher(
        None, matching.normalize_name(a), matching.normalize_name(b)
    ).ratio()


def _distance(a, b):
    return matching.haversine_m(a.get("lat"), a.get("lng"), b.get("lat"), b.get("lng"))


def is_same_place(existing, poi, max_distance_m=DEFAULT_MAX_DISTANCE_M):
    """判定既有餐廳與 OSM POI 是否同一家。回傳 (bool, 理由, 距離m)。"""
    name_sim = matching.name_similarity(existing.get("name", ""), poi.get("name", ""))
    distance = _distance(existing, poi)
    addr_sim = address_similarity(existing.get("address"), poi.get("address"))

    if name_sim < 0.85:
        return False, "name_mismatch", distance
    if distance is not None:
        if distance <= max_distance_m:
            return True, "name_and_distance", distance
        return False, "same_name_far_branch", distance
    # 無座標可比：靠地址
    if addr_sim is not None:
        if addr_sim >= 0.7:
            return True, "name_and_address", None
        return False, "address_mismatch", None
    # 無座標無地址：同行政區且店名幾乎相同才合併，避免分店誤合
    if (name_sim >= 0.95 and existing.get("district")
            and existing.get("district") == poi.get("district")):
        return True, "name_and_district", None
    return False, "insufficient_evidence", None


def stable_id(poi, taken_ids):
    """新餐廳穩定 id：slug + 短 hash（同資料重跑結果一致）。"""
    name = poi.get("name", "")
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        slug = "restaurant"
    digest = hashlib.sha1(
        f"{matching.normalize_name(name)}|{poi.get('lat')}|{poi.get('lng')}|{poi.get('osm_id')}"
        .encode("utf-8")
    ).hexdigest()[:8]
    candidate = f"{slug}-{digest}"
    suffix = 2
    while candidate in taken_ids:
        candidate = f"{slug}-{digest}-{suffix}"
        suffix += 1
    return candidate


def _provenance_of(restaurant):
    provenance = dict(restaurant.get("provenance") or {})
    source = restaurant.get("source") or "seed"
    for field in ("name", "branch", "district", "cuisine", "address", "lat", "lng",
                  "phone", "website", "opening_hours"):
        if restaurant.get(field) not in (None, [], "") and field not in provenance:
            provenance[field] = source
    return provenance


def _merge_into(existing, poi):
    """把 POI 資訊併入既有餐廳：seed 優先，OSM 補缺漏，記錄 provenance。"""
    provenance = _provenance_of(existing)
    for field in _FILL_FIELDS:
        if existing.get(field) in (None, "", []) and poi.get(field) not in (None, "", []):
            existing[field] = poi[field]
            provenance[field] = "osm"
    # 菜系聯集（OSM 英文先映射中文）
    cuisine = list(existing.get("cuisine") or [])
    for item in map_cuisine(poi.get("cuisine")):
        if item not in cuisine:
            cuisine.append(item)
            provenance.setdefault("cuisine", existing.get("source") or "seed")
            if len(cuisine) > len(existing.get("cuisine") or []):
                provenance["cuisine"] = provenance.get("cuisine", "seed") + "+osm" \
                    if "osm" not in provenance.get("cuisine", "") else provenance["cuisine"]
    existing["cuisine"] = cuisine
    if not existing.get("district"):
        district = district_from_address(existing.get("address"))
        if district:
            existing["district"] = district
            provenance["district"] = "osm-address"
    existing["osm_id"] = poi.get("osm_id")
    osm_ids = existing.setdefault("osm_ids", [])
    if poi.get("osm_id") is not None and poi["osm_id"] not in osm_ids:
        osm_ids.append(poi["osm_id"])
    existing["provenance"] = provenance
    return existing


def _new_restaurant(poi, taken_ids):
    restaurant = copy.deepcopy(poi)
    restaurant["id"] = stable_id(poi, taken_ids)
    restaurant["cuisine"] = map_cuisine(poi.get("cuisine"))
    if not restaurant.get("district") or restaurant["district"] not in TAIPEI_DISTRICTS:
        restaurant["district"] = district_from_address(restaurant.get("address"))
    restaurant.setdefault("articles", [])
    restaurant.setdefault("ptt_posts", [])
    restaurant.setdefault("tags", [])
    restaurant["source"] = "osm"
    restaurant["osm_ids"] = [poi["osm_id"]] if poi.get("osm_id") is not None else []
    restaurant["provenance"] = {
        field: "osm"
        for field in ("name", "district", "cuisine", "address", "lat", "lng",
                      "phone", "website", "opening_hours")
        if restaurant.get(field) not in (None, [], "")
    }
    return restaurant


class _Grid:
    """座標網格索引：全台北 1.4 萬家時，只比對附近格子裡的店。"""

    def __init__(self, cell_m):
        self._lat = max(cell_m, 30) / 110_000
        self._lng = max(cell_m, 30) / 99_000  # 台北緯度約 100 公里／度，取小一點保守
        self._cells, self._no_coords = {}, []

    def _cell(self, place):
        return (math.floor(place["lat"] / self._lat), math.floor(place["lng"] / self._lng))

    def add(self, position, place):
        if place.get("lat") is None or place.get("lng") is None:
            self._no_coords.append(position)
        else:
            self._cells.setdefault(self._cell(place), []).append(position)

    def near(self, place, total):
        if place.get("lat") is None or place.get("lng") is None:
            return range(total)
        row, col = self._cell(place)
        found = list(self._no_coords)
        for r in (row - 1, row, row + 1):
            for c in (col - 1, col, col + 1):
                found.extend(self._cells.get((r, c), ()))
        return sorted(found)


def _plain(name):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name or "")).lower()


def merge_restaurants(existing_list, pois, max_distance_m=DEFAULT_MAX_DISTANCE_M):
    """合併 OSM POI 進既有餐廳清單。

    回傳 (restaurants, report)：report 含 merged / added / possible_duplicates 明細。
    不修改傳入的 existing_list（深拷貝後操作）。
    """
    restaurants = copy.deepcopy(existing_list)
    for restaurant in restaurants:
        restaurant.setdefault("articles", [])
        restaurant.setdefault("ptt_posts", [])
        restaurant["provenance"] = _provenance_of(restaurant)
    taken_ids = {r.get("id") for r in restaurants}
    report = {"merged": [], "added": [], "possible_duplicates": []}

    grid = _Grid(max_distance_m)
    for position, restaurant in enumerate(restaurants):
        grid.add(position, restaurant)

    for poi in pois or []:
        if not poi.get("name"):
            continue
        match = None
        nearby = [restaurants[i] for i in grid.near(poi, len(restaurants))]
        for restaurant in nearby:
            # OSM 自己的兩筆只在店名完全相同時合併；模糊比對會把相鄰的
            # 「豆漿」與「永和豆漿」這類不同店誤合
            if (restaurant.get("source") == "osm"
                    and _plain(restaurant.get("name")) != _plain(poi.get("name"))):
                continue
            same, reason, distance = is_same_place(restaurant, poi, max_distance_m)
            if same:
                match = (restaurant, reason, distance)
                break
        if match:
            restaurant, reason, distance = match
            _merge_into(restaurant, poi)
            report["merged"].append({
                "into_id": restaurant.get("id"),
                "into_name": restaurant.get("name"),
                "osm_id": poi.get("osm_id"),
                "reason": reason,
                "distance_m": round(distance, 1) if distance is not None else None,
            })
            continue
        # 與策展資料不同名但同位置：疑似改名/重複，不自動合併，記錄供人工確認
        # （OSM 店家彼此相鄰是常態，不列入）
        for restaurant in nearby:
            if restaurant.get("source") == "osm":
                continue
            distance = _distance(restaurant, poi)
            if distance is not None and distance <= 30:
                report["possible_duplicates"].append({
                    "existing_id": restaurant.get("id"),
                    "existing_name": restaurant.get("name"),
                    "poi_name": poi.get("name"),
                    "osm_id": poi.get("osm_id"),
                    "distance_m": round(distance, 1),
                })
                break
        new = _new_restaurant(poi, taken_ids)
        taken_ids.add(new["id"])
        restaurants.append(new)
        grid.add(len(restaurants) - 1, new)
        report["added"].append({
            "id": new["id"], "name": new["name"], "osm_id": poi.get("osm_id"),
            "district": new.get("district"),
        })
    return restaurants, report
