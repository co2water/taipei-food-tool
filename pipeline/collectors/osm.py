"""OpenStreetMap / Overpass 餐廳 POI 收集器。

只負責「建構查詢」與「解析回應」兩件事分離，解析函式可離線測試。
OSM 資料採 ODbL 授權，使用時須標註來源（見 docs/DATA_POLICY.md）。
"""
from __future__ import annotations

import gzip
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_MIRROR = "https://maps.mail.ru/osm/tools/overpass/api/interpreter"  # 主站滿載時輪流試的公開鏡像，同一份 OSM 資料
USER_AGENT = "taipei-food-tool/0.1 (+https://github.com/co2water/taipei-food-tool)"

# 台北市大致範圍 (south, west, north, east)
TAIPEI_BBOX = (24.96, 121.45, 25.21, 121.67)
CLOSED_RE = re.compile("停業|歇業")  # 店名註明「(已停業)」
FOOD_AMENITIES = ("restaurant", "cafe", "fast_food", "food_court", "bar", "pub")


def build_overpass_query(bbox=TAIPEI_BBOX, amenities=FOOD_AMENITIES, timeout=90):
    """建構 Overpass QL 查詢字串（node/way/relation 都查，out center 給中心座標）。"""
    south, west, north, east = bbox
    clauses = []
    for amenity in amenities:
        for kind in ("node", "way", "relation"):
            clauses.append(
                f'  {kind}["amenity"="{amenity}"]["name"]({south},{west},{north},{east});'
            )
    body = "\n".join(clauses)
    return f"[out:json][timeout:{timeout}];\n(\n{body}\n);\nout center tags;"


def build_city_query(city="臺北市", amenities=FOOD_AMENITIES, timeout=170):
    """以行政區域（而非方框）查詢，各城市的店才不會混在一起。"""
    kinds = "|".join(amenities)
    return (
        f"[out:json][timeout:{timeout}];\n"
        f'area["name"="{city}"]["admin_level"="4"]->.city;\n'
        f'nwr["amenity"~"^({kinds})$"]["name"](area.city);\n'
        "out center tags;"
    )


def _district_from_tags(tags):
    for key in ("addr:district", "addr:suburb", "addr:city_district"):
        if tags.get(key):
            return tags[key]
    return None


def _address_from_tags(tags):
    if tags.get("addr:full"):
        return tags["addr:full"]
    parts = [
        tags.get("addr:city", ""),
        tags.get("addr:district", ""),
        tags.get("addr:street", ""),
        tags.get("addr:housenumber", ""),
    ]
    address = "".join(p for p in parts if p)
    return address or None


def parse_overpass_response(payload):
    """把 Overpass JSON 解析成餐廳 dict 列表。payload 可為 dict 或 JSON 字串。"""
    if isinstance(payload, (str, bytes)):
        payload = json.loads(payload)
    restaurants = []
    for element in payload.get("elements", []):
        tags = element.get("tags", {}) or {}
        name = tags.get("name:zh-TW") or tags.get("name") or tags.get("name:zh")
        if not name or CLOSED_RE.search(name):
            continue
        lat = element.get("lat")
        lng = element.get("lon")
        center = element.get("center") or {}
        if lat is None:
            lat = center.get("lat")
        if lng is None:
            lng = center.get("lon")
        cuisine = tags.get("cuisine", "")
        restaurants.append(
            {
                "id": f"osm-{element.get('type', 'node')}-{element.get('id')}",
                "name": name,
                "branch": tags.get("branch"),
                "district": _district_from_tags(tags),
                "cuisine": [c.strip() for c in cuisine.split(";") if c.strip()],
                "address": _address_from_tags(tags),
                "lat": lat,
                "lng": lng,
                "phone": tags.get("phone") or tags.get("contact:phone"),
                "website": tags.get("website") or tags.get("contact:website"),
                "opening_hours": tags.get("opening_hours"),
                "place_id": None,
                "price_level": None,
                "tags": [],
                "sample": False,
                "source": "osm",
                "osm_id": element.get("id"),
                "osm_ref": f"{element.get('type', 'node')}/{element.get('id')}",
                "amenity": tags.get("amenity"),
                "chain": bool(tags.get("brand") or tags.get("brand:wikidata")),
                "articles": [],
                "ptt_posts": [],
                "score": None,
                "summary": None,
            }
        )
    return restaurants


def fetch_osm_restaurants(bbox=TAIPEI_BBOX, timeout=120):
    """實際呼叫 Overpass API（請節制頻率，建議每日至多一次）。"""
    query = build_overpass_query(bbox=bbox)
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    request = urllib.request.Request(
        OVERPASS_URL, data=data, headers={"User-Agent": USER_AGENT}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8")
    return parse_overpass_response(payload)


def fetch_city_restaurants(city="臺北市", timeout=240, attempts=5, first_wait=20, sleep=time.sleep):
    """抓整個城市（例：臺北市、新竹縣）的店家。Overpass 常滿載（429/502/504），以指數退避重試，主站與鏡像輪流。"""
    data = urllib.parse.urlencode({"data": build_city_query(city)}).encode("utf-8")
    for attempt in range(attempts):
        request = urllib.request.Request(
            (OVERPASS_URL, OVERPASS_MIRROR)[attempt % 2], data=data,
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
            payload = json.loads(body.decode("utf-8"))
            if payload.get("remark"):  # 查詢中途逾時仍回 200，資料不完整
                raise ValueError(f"Overpass 回應不完整：{payload['remark'][:120]}")
            return parse_overpass_response(payload)
        except (OSError, ValueError, http.client.HTTPException, EOFError, zlib.error) as err:  # 含傳到一半斷線
            if attempt == attempts - 1:
                raise
            wait = first_wait * 2 ** attempt
            print(f"Overpass 失敗（{err}），{wait} 秒後重試")
            sleep(wait)
