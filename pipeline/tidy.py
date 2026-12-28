"""真實建置的資料整理：補行政區與菜系、穩定 id、輸出給網站用的精簡檔。"""
from __future__ import annotations

import re

from . import addresses
from .cities import ALL_DISTRICTS

# 店名關鍵字 -> 菜系。只收幾乎不會誤判的詞；前面的優先
NAME_CUISINE = (
    ("牛肉麵", "牛肉麵"), ("牛肉面", "牛肉麵"), ("麻辣", "火鍋"), ("火鍋", "火鍋"),
    ("涮涮", "火鍋"), ("臭臭鍋", "火鍋"), ("石頭鍋", "火鍋"), ("羊肉爐", "火鍋"),
    ("薑母鴨", "火鍋"), ("拉麵", "拉麵"), ("壽司", "壽司"), ("燒肉", "燒肉"),
    ("居酒屋", "居酒屋"), ("鐵板燒", "鐵板燒"), ("牛排", "牛排"), ("披薩", "披薩"),
    ("漢堡", "漢堡"), ("咖哩", "咖哩"), ("水餃", "餃子"), ("鍋貼", "餃子"),
    ("小籠", "小籠包"), ("滷肉飯", "滷肉飯"), ("魯肉飯", "滷肉飯"), ("雞肉飯", "雞肉飯"),
    ("早餐", "早餐"), ("豆漿", "早餐"), ("美而美", "早餐"), ("早午餐", "早午餐"),
    ("便當", "便當"), ("自助餐", "自助餐"), ("熱炒", "熱炒"), ("海鮮", "海鮮"),
    ("素食", "素食"), ("蔬食", "素食"), ("港式", "港式"), ("燒臘", "港式"),
    ("印度料理", "印度"), ("泰式", "泰式"), ("越南", "越式"), ("韓式", "韓式"), ("義大利", "義式"),
    ("日本料理", "日式"), ("炸雞", "炸雞"), ("鹽酥雞", "炸雞"), ("豆花", "甜點"),
    ("甜點", "甜點"), ("冰店", "冰品"), ("咖啡", "咖啡"), ("麵線", "小吃"),
    ("小吃", "小吃"), ("滷味", "小吃"), ("麵店", "麵食"), ("麵館", "麵食"),
)
AMENITY_CUISINE = {"cafe": "咖啡", "fast_food": "速食", "bar": "酒吧", "pub": "酒吧",
                   "food_court": "美食街"}
# OSM 上寫法不一的中文標籤統一；不在白名單內的自由填寫值（「蛋餅_麵線」之類）不進篩選
CUISINE_ALIAS = {"水餃": "餃子", "蒸餃": "餃子", "早餐店": "早餐", "中式早餐": "早餐",
                 "西式早餐": "早餐", "日式料理": "日式", "港式飲茶": "港式", "港式料理": "港式",
                 "港式茶餐廳": "港式", "粵菜": "港式", "燒臘": "港式", "台式料理": "台式",
                 "牛排館": "牛排", "涮涮鍋": "火鍋", "麻辣鍋": "火鍋", "麻辣": "火鍋",
                 "壽喜燒": "火鍋", "義大利麵": "義式", "豆花": "甜點", "蛋糕": "甜點",
                 "甜甜圈": "甜點", "鬆餅": "甜點", "麵包": "烘焙", "貝果": "烘焙", "飲品": "手搖飲",
                 "珍珠奶茶": "手搖飲", "果汁": "手搖飲", "滷味": "小吃", "串燒": "燒烤",
                 "粥品": "小吃", "湯品": "小吃", "雞排": "炸雞", "炸物": "炸雞"}
CUISINE_VOCAB = {
    "牛肉麵", "火鍋", "拉麵", "壽司", "燒肉", "居酒屋", "鐵板燒", "牛排", "披薩", "漢堡", "咖哩",
    "餃子", "小籠包", "滷肉飯", "雞肉飯", "早餐", "早午餐", "便當", "自助餐", "吃到飽", "熱炒",
    "海鮮", "素食", "港式", "泰式", "越式", "韓式", "義式", "日式", "炸雞", "甜點", "冰品", "咖啡",
    "小吃", "麵食", "速食", "酒吧", "美食街", "中式", "台式", "美式", "法式", "印度", "三明治",
    "手搖飲", "茶飲", "丼飯", "燒烤", "烘焙", "餐酒館", "墨西哥", "德式", "西班牙", "地中海",
    "印尼", "馬來西亞", "土耳其", "川菜", "江浙",
}


def clean_cuisine(values):
    cleaned = []
    for value in values or []:
        for part in re.split(r"[_、，,/]", value):
            part = CUISINE_ALIAS.get(part.strip(), part.strip())
            if part in CUISINE_VOCAB and part not in cleaned:
                cleaned.append(part)
    return cleaned


def guess_cuisine(name, amenity):
    """回傳 (菜系, 來源)；判斷不出來回 ([], None)，不猜。"""
    for keyword, cuisine in NAME_CUISINE:
        if keyword in (name or ""):
            return [cuisine], "name"
    if amenity in AMENITY_CUISINE:
        return [AMENITY_CUISINE[amenity]], "amenity"
    return [], None


def safe_url(url):
    """OSM 任何人都能編輯，只接受 http(s) 網址，擋掉 javascript: 之類。"""
    url = (url or "").strip()
    if url.lower().startswith(("http://", "https://")):
        return url
    return None


def prepare(restaurants, locator):
    """就地補齊欄位。id 用 OSM 編號，資料更新後收藏與分享連結仍有效。"""
    for r in restaurants:
        if r.get("source") == "osm" and r.get("osm_ref"):
            r["id"] = r["osm_ref"].replace("/", "-")
        district = locator.locate(r.get("lat"), r.get("lng"))
        if r.get("source") == "osm" and district:
            written = addresses.place_in(r.get("address"))
            # 座標落點比手填的地址標籤可靠；但緊貼界線時相信地址（東港漁港的店在 OSM 界線上差幾十公尺）
            if written and written != district and locator.near(written, r["lat"], r["lng"], 80):
                district = written
            r["district"] = district
        elif r.get("district") not in ALL_DISTRICTS:
            r["district"] = district
        cuisine = clean_cuisine(r.get("cuisine"))
        guessed, source = guess_cuisine(r.get("name"), r.get("amenity"))
        if not cuisine:
            cuisine = guessed
            r["cuisine_guessed"] = source == "name"
        elif source == "name" and guessed[0] not in cuisine:
            cuisine += guessed  # OSM 只標「中式」的牛肉麵店，也要能用「牛肉麵」篩到
        r["cuisine"] = cuisine
        r["website"] = safe_url(r.get("website"))


_PLACE_FIELDS = ("id", "name", "branch", "district", "cuisine", "cuisine_guessed", "address",
                 "lat", "lng", "phone", "website", "opening_hours", "place_id", "osm_ref",
                 "chain", "tags", "summary", "score", "price", "michelin", "info", "at")
_POST_FIELDS = ("title", "url", "date", "author", "source", "push_count", "push", "boo",
                "summary", "summary_source", "sponsored", "sponsored_suspected",
                "district", "city", "address", "roundup", "price")


def _pick(item, fields):
    return {k: item[k] for k in fields if item.get(k) not in (None, "", [], False)}


def compact_post(post):
    out = _pick(post, _POST_FIELDS)
    if out.get("author") == out.get("source"):  # 部落格的作者就是來源，不重複列
        out.pop("author", None)
    return out


def compact(restaurant):
    """只留網站用得到、且有值的欄位（四萬家左右，檔案大小有感）。"""
    out = _pick(restaurant, _PLACE_FIELDS)
    for field in ("lat", "lng"):
        if field in out:
            out[field] = round(out[field], 5)
    score = restaurant.get("score") or {}
    if score.get("samples") or score.get("overall") is not None:
        out["score"] = {k: score[k] for k in
                        ("overall", "blog", "ptt", "community", "samples", "ranked")}
    else:
        out.pop("score", None)
    for field in ("articles", "ptt_posts"):
        if restaurant.get(field):
            out[field] = [compact_post(p) for p in restaurant[field]]
    return out
