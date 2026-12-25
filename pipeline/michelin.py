"""把《臺灣米其林指南》名單（data/michelin.json）標到店家上。

名單是人工整理的事實（店名、獎項、地址），一年改一次。已用 osm 欄位指定 OSM 店家的直接標記；
OSM 沒收錄的就新增一家，等 OSM 補上同名店家後會自動併過去。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import matching
from .cities import ALL_DISTRICTS

PATH = Path(__file__).resolve().parent.parent / "data" / "michelin.json"
AWARDS = ("star3", "star2", "star1", "bib", "selected")
SAME_NAME = 0.95


INFO_PLACE = ("phone", "website", "opening_hours")  # 查證過的值取代 OSM 的
INFO_EXTRA = ("checked", "status", "reserve", "booking_url", "sources")


def load(path=PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _near_same_name(restaurants, entry):
    """OSM 上同名且在 150 公尺內的店；有兩家以上無法判斷就不採用。"""
    found = []
    for r in restaurants:
        distance = matching.haversine_m(r.get("lat"), r.get("lng"), entry["lat"], entry["lng"])
        if distance is None or distance > matching.SAME_PLACE_M or r.get("michelin"):
            continue
        if any(matching.name_similarity(name, r.get("name")) >= SAME_NAME
               for name in (entry["name"], entry.get("name_en")) if name):
            found.append(r)
    return found[0] if len(found) == 1 else None


def _new_shop(entry):
    digest = hashlib.sha1(entry["name"].encode("utf-8")).hexdigest()[:8]
    return {"id": f"michelin-{digest}", "name": entry["name"], "cuisine": [], "tags": [],
            "lat": entry["lat"], "lng": entry["lng"], "source": "michelin",
            "articles": [], "ptt_posts": []}


def apply(restaurants, guide):
    """就地標記並補上缺的店；回傳 {"tagged": 幾家, "added": 幾家}。"""
    replaced = {ref for entry in guide["restaurants"] for ref in entry.get("replaces", ())}
    restaurants[:] = [r for r in restaurants if r.get("osm_ref") not in replaced]  # 搬遷前的舊點
    by_ref = {r["osm_ref"]: r for r in restaurants if r.get("osm_ref")}
    year, added = guide["meta"]["year"], 0
    pending = []
    for entry in guide["restaurants"]:  # 先標指定的，避免被同名比對搶走
        shop = by_ref.get(entry.get("osm"))
        if shop is None:
            pending.append(entry)
        else:
            _tag(shop, entry, year)
    for entry in pending:
        # osm 寫 null：附近的同名店是別的分店，不要併
        shop = _near_same_name(restaurants, entry) if entry.get("osm", "") is not None else None
        if shop is None:
            shop = _new_shop(entry)
            restaurants.append(shop)
            added += 1
        _tag(shop, entry, year)
    return {"tagged": len(guide["restaurants"]), "added": added}


def _tag(shop, entry, year):
    shop["michelin"] = {"award": entry["award"], "year": year}
    if entry.get("notice"):
        shop["michelin"]["notice"] = entry["notice"]
    names = [n for n in (entry["name"], entry.get("name_en"))
             if n and matching.fold(n) not in matching.fold(shop["name"])]
    if names:  # 指南用的店名和地圖上不同時，兩個都要搜得到
        shop["michelin"]["names"] = names
    if not shop.get("cuisine") or shop.get("cuisine_guessed"):
        shop["cuisine"] = list(entry["cuisine"])
        shop["cuisine_guessed"] = False
    if not shop.get("address"):
        shop["address"] = entry["address"]
    if shop.get("district") not in ALL_DISTRICTS:
        shop["district"] = entry["district"]
    _add_info(shop, entry.get("info") or {})


def _add_info(shop, info):
    """人工查證的電話、營業時間、費用與訂位；沒查到的欄位維持原樣。"""
    if not info:
        return
    for key in INFO_PLACE:
        if info.get(key):
            shop[key] = info[key]
    if info.get("price") and not shop.get("price_per_person"):
        shop["price_per_person"], shop["price_note"] = info["price"], info["price_note"]
    shop["info"] = {key: info[key] for key in INFO_EXTRA if info.get(key)}
