"""把地圖（OSM）沒收錄、但推薦會用到的店補成店家，讓地圖、搜尋和「附近」找得到。

只補認得出店名、有單店食記、也查得到門牌座標的店；食記滿一年退出後，店家也跟著退出。
"""
from __future__ import annotations

import hashlib

from . import addresses, cities, doors, matching, prices, recommend, tidy

TWIN_M, TWIN_NAME = 50, 0.85  # 這麼近、店名又幾乎一樣，就是地圖上那家（「五燈獎豬腳滷肉飯」和「五燈獎豬腳魯肉飯」）
SAME_SHOP_M = 200  # 只靠店名接到的店，食記寫的門牌離它更遠就是別的分店
NO_SCORE = {"overall": None, "blog": None, "ptt": None, "community": None, "samples": 0, "ranked": False}


def _phone(phones):
    """幾篇食記寫的市話一致才採用，換回一般寫法：「5-5346701」→「05 534 6701」。"""
    phones = set(phones)
    if len(phones) != 1:
        return None
    area, _, number = phones.pop().rpartition("-")
    if area == "8" and number[0] in "23":  # 金門 082、馬祖 0836 的區碼較長
        return f"082 {number[1:]}" if number[0] == "2" else f"0836 {number[2:]}"
    return f"0{area or 2} {number[:-4]} {number[-4:]}"


def _digits(phone):
    """比對用：去掉國碼與開頭的 0（「+886 2 2700 1234」「02 2700 1234」「27001234」都一樣）。"""
    digits = "".join(c for c in phone or "" if c.isdigit())
    digits = digits.removeprefix("886").lstrip("0")
    return digits[1:] if len(digits) == 9 and digits[0] == "2" else digits


def _twin(shops, name, address, at, phone):
    """地圖上其實就是這家的店：很近、店名幾乎一樣，電話與門牌都沒有寫成別的。"""
    def fits(shop):
        theirs = matching.normalize_name(shop["name"])
        if len(theirs) < 3 or matching.is_generic(theirs):  # 地圖上只寫「肉圓」「牛肉麵」，不能確定是哪一家
            return False
        away = matching.haversine_m(shop.get("lat"), shop.get("lng"), at[0], at[1])
        ours, theirs = addresses.street_key(address), addresses.street_key(shop.get("address"))
        return (away is not None and away <= TWIN_M and matching.name_similarity(name, shop["name"]) >= TWIN_NAME
                and (not phone or not shop.get("phone") or _digits(phone) == _digits(shop["phone"]))
                and (not theirs or ours == theirs))
    found = [s for s in shops if fits(s)]
    return found[0] if len(found) == 1 else None


def _new_shop(district, name, kind, address, at, posts, phone, used):
    digest = hashlib.sha1(f"{district}|{name}".encode("utf-8")).hexdigest()[:8]
    if f"place-{digest}" in used:  # 同一區同名的兩家
        digest = hashlib.sha1(f"{district}|{name}|{addresses.street_key(address)}".encode("utf-8")).hexdigest()[:8]
    cuisine, source = tidy.guess_cuisine(f"{name} {kind}".strip(), None)
    shop = {"id": f"place-{digest}", "name": name, "district": district, "address": address, "phone": phone,
            "cuisine": cuisine, "cuisine_guessed": source == "name", "tags": [k for k in kind.split("、") if k], "lat": at[0], "lng": at[1], "at": "near" if at[2] else "door"}
    shop["price"] = prices.for_restaurant({**shop, "articles": posts})
    return shop


def _elsewhere(shop, post, points):
    """食記寫的門牌離這家店很遠：寫的是同名的別家分店。"""
    at = doors.find(points, post.get("district"), post.get("address"))
    away = at and matching.haversine_m(shop.get("lat"), shop.get("lng"), at[0], at[1])
    return bool(away and away > SAME_SHOP_M)


def _own_phone(phone, district, at, owners):
    """食記常順帶寫到別家的電話：外地的、或別處的店已經在用的都不採用。"""
    if not phone or not addresses.phone_in_city(phone, cities.city_of(district)):
        return False
    return not any((away := matching.haversine_m(s.get("lat"), s.get("lng"), at[0], at[1])) is None or away > SAME_SHOP_M
                   for s in owners.get(_digits(phone), ()))


def _attach(shop, posts):
    """把食記掛到店家上；評分不重算，只更新作者人數。"""
    for field, ptt in (("articles", False), ("ptt_posts", True)):
        shop[field] = shop.get(field, []) + [tidy.compact_post(p) for p in posts if (p.get("source") == "ptt") is ptt]
    shop["score"] = {**NO_SCORE, **shop.get("score", {}),
                     "samples": len({recommend.author(p) for p in shop["articles"] + shop["ptt_posts"]})}


def add(payload, listed, points, phones=None):
    """就地把店家加進 payload，並把推薦依據的食記掛到店家上；回傳補了 id 的店名對照，給 recommend.build 用。

    phones 是 {食記網址: 食記寫的電話}。"""
    phones, added, on_map, owners = phones or {}, [], {}, {}
    for shop in payload["restaurants"]:
        on_map.setdefault(shop.get("district"), []).append(shop)
        if shop.get("phone"):
            owners.setdefault(_digits(shop["phone"]), []).append(shop)
    listed = {d: [dict(i) for i in items] for d, items in listed.items()}
    by_url = {p["url"]: p for p in payload["latest_posts"]}
    for district, entries in recommend.candidates(payload, listed):
        for entry in entries:
            shop, item = entry["shop"], entry["listed"]
            if shop and item and matching.fold(item["name"]) not in matching.fold(shop["name"]):
                shop["tags"] = [*shop.get("tags", []), item["name"]]  # 推薦用的店名和地圖不同，兩個都要搜得到
            posts = sorted((p for p in entry["posts"] if p["url"] in by_url and not by_url[p["url"]].get("restaurant_id")), key=lambda p: p.get("date") or "", reverse=True)
            if shop and not item.get("id"):
                posts = [p for p in posts if not _elsewhere(shop, p, points)]
            if not posts:
                continue
            if not shop:
                address = item.get("address") or recommend.address_of(entry)
                at = doors.find(points, district, address)
                if not at:
                    continue
                found = [phones.get(p["url"]) for p in posts] if item.get("phone", "") is not None else []
                phone = _phone(n for n in found if _own_phone(n, district, at, owners))
                if item.get("id", "") is not None:  # 寫 null 的，已確認地圖上的同名店是別家
                    shop = _twin(on_map.get(district, ()), entry["name"], address, at, phone)
                if not shop:
                    shop = _new_shop(district, entry["name"], item.get("kind") or "", address, at, posts, phone, {s["id"] for s in added})
                    added.append(shop)
                for one in listed.get(district, ()):
                    if one["name"] == entry["name"]:
                        one["id"] = shop["id"]
            _attach(shop, posts)
            for post in posts:
                by_url[post["url"]]["restaurant_id"] = shop["id"]
    payload["restaurants"] += [tidy.compact(shop) for shop in added]
    payload["meta"]["count"] = len(payload["restaurants"])
    payload["meta"]["places_added"] = len(added)
    return listed
