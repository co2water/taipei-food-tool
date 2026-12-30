"""資料載入與查詢邏輯（標準函式庫，與 MCP SDK 無關，可離線測試）。

資料就是網站公開的 data/restaurants.json。本機快取 6 小時；連不上時沿用舊快取並註明。
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from . import __version__

SITE = "https://co2water.github.io/taipei-food-tool/"
DATA_URL = SITE + "data/restaurants.json"
USER_AGENT = f"taipei-food-mcp/{__version__} (+https://github.com/co2water/taipei-food-tool)"
CACHE_SECONDS = 6 * 3600
MAX_LIMIT = 50
ATTRIBUTION = "店家資料 © OpenStreetMap contributors (ODbL)，部分座標取自縣市政府門牌資料、內政部警政署與交通部觀光署的開放資料；食記著作權屬原作者，引用時請附原文連結。"


PRICE_TIERS = {"low": "500 元以下", "mid": "501–3000 元", "high": "超過 3000 元"}
PRICE_BASIS = {"stated": "食記寫明", "menu": "由食記的餐點價格推估", "type": "由店型或連鎖品牌推估", "curated": "站長填寫"}


MICHELIN = {"star3": "米其林三星", "star2": "米其林二星", "star1": "米其林一星",
            "bib": "必比登推介", "selected": "米其林入選（原餐盤）"}
MICHELIN_FILTERS = {"any": tuple(MICHELIN), "star": ("star3", "star2", "star1"),
                    "bib": ("bib",), "selected": ("selected",)}


RESERVE = {"online": "可線上訂位", "web": "可線上訂位，連結請見店家官網或社群", "phone": "電話或私訊訂位", "walkin": "不接受訂位，現場候位"}


class FoodError(ValueError):
    """查詢條件有誤；訊息會直接回給 agent，要說明怎麼改。"""


def _cache_path():
    if os.environ.get("TAIPEI_FOOD_CACHE"):
        return Path(os.environ["TAIPEI_FOOD_CACHE"])
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ["LOCALAPPDATA"])
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "taipei-food-mcp" / "restaurants.json"


# 比鄉鎮名更常用的地名
LANDMARKS = {"小琉球": "琉球鄉", "墾丁": "恆春鎮", "日月潭": "魚池鄉", "清境": "仁愛鄉", "奮起湖": "竹崎鄉", "都蘭": "東河鄉",
             "吉貝": "白沙鄉", "二崁": "西嶼鄉", "小金門": "烈嶼鄉", "東莒": "莒光鄉", "西莒": "莒光鄉"}

# 台灣本島與小島、澎湖、金門（含烏坵）、馬祖的範圍：南、西、北、東
BOUNDS = ((21.85, 120.0, 25.35, 122.05), (23.15, 119.25, 23.85, 119.75), (24.3, 118.1, 25.05, 119.5), (25.9, 119.8, 26.45, 120.55))


def fold(text):
    text = unicodedata.normalize("NFKC", str(text or "")).lower().replace("臺", "台")
    return re.sub(r"\s+", "", text)


def _clean(text, limit=200):
    """第三方文字：拿掉控制與不可見字元並截短。"""
    text = "".join(" " if ch in "\r\n\t" else ch for ch in str(text or "")
                   if ch in "\r\n\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs"))
    return re.sub(r" {2,}", " ", text).strip()[:limit]


def distance_m(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 2 * 6_371_000 * math.asin(math.sqrt(a))


class Store:
    """載入並保存目前的資料；source 可以是網址或本機檔案路徑。"""

    def __init__(self, source=None, cache=None, clock=time.time, opener=urllib.request.urlopen):
        self.source = source or os.environ.get("TAIPEI_FOOD_DATA") or DATA_URL
        self.cache = Path(cache) if cache else _cache_path()
        self._clock, self._open = clock, opener
        self._checked, self._index, self.warning = None, None, None
        self._lock = threading.Lock()  # HTTP 模式下工具可能同時被呼叫

    def index(self):
        with self._lock:
            now = self._clock()
            if self._index is None or now - self._checked > CACHE_SECONDS:
                self._index, self._checked = Index(self._load(now)), now
            return self._index

    def _load(self, now):
        self.warning = None
        if not self.source.lower().startswith(("http://", "https://")):
            return json.loads(Path(self.source).read_text(encoding="utf-8"))
        cached = None
        try:
            cached = json.loads(self.cache.read_text(encoding="utf-8"))
            if cached.get("source") != self.source:
                cached = None
            elif 0 <= now - cached["saved_at"] < CACHE_SECONDS:
                return cached["payload"]
        except (OSError, ValueError, KeyError):
            cached = None
        try:
            request = urllib.request.Request(self.source, headers={"User-Agent": USER_AGENT})
            with self._open(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not payload.get("restaurants"):
                raise ValueError("資料檔沒有店家")
        except (OSError, ValueError) as err:
            if cached:
                self.warning = "連不上資料來源，以下是先前下載的資料。"
                return cached["payload"]
            raise FoodError(f"無法下載餐廳資料（{type(err).__name__}）。請檢查網路後再試。") from err
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            temp = self.cache.with_suffix(f".{os.getpid()}.tmp")
            temp.write_text(json.dumps({"source": self.source, "saved_at": now, "payload": payload},
                                       ensure_ascii=False), encoding="utf-8")
            temp.replace(self.cache)
        except OSError:
            pass  # 無法寫快取時只是下次重新下載
        return payload


class Index:
    def __init__(self, payload):
        self.meta = payload.get("meta", {})
        self.shops = payload["restaurants"]
        self.posts = payload.get("latest_posts")
        if self.posts is None:  # 範例建置沒有總表，從各店的食記湊出來
            self.posts = sorted(({**p, "restaurant_id": r["id"]} for r in self.shops for p in _posts_of(r)),
                                key=lambda p: p.get("date") or "", reverse=True)
        self.by_id = {r["id"]: r for r in self.shops}
        self.picks = payload.get("recommendations") or {}  # {市: {行政區: [推薦]}}
        # 舊資料沒有 meta.cities，視為只有台北市
        cities = self.meta.get("cities") or {"台北市": sorted({r["district"] for r in self.shops if r.get("district")})}
        self.city_of = {d: city for city, districts in cities.items() for d in districts}
        # 「台中大安區」-> 「台中市大安區」、「竹北市」-> 「新竹縣竹北市」；其餘就是市名加區名
        names = self.meta.get("official_names") or {}
        self.official = {d: names.get(d, city + d) for d, city in self.city_of.items()}
        self.cities = {city: sum(self.city_of.get(r.get("district")) == city for r in self.shops) for city in cities}
        self.nickname = {"連江縣": "馬祖"}  # 大家說的是馬祖，搜尋「馬祖 海鮮」也要找得到
        self.shop_text = {r["id"]: fold(" ".join(map(str, (
            r.get("name"), r.get("branch") or "", r.get("district") or "", r.get("address") or "",
            *r.get("cuisine", ()), *r.get("tags", ()), *(r.get("michelin") or {}).get("names", ()),
            self.city_of.get(r.get("district"), ""), self.nickname.get(self.city_of.get(r.get("district")), ""), self.official.get(r.get("district"), ""))))) for r in self.shops}
        self.districts, self.cuisines = {}, {}
        for r in self.shops:
            if r.get("district"):
                self.districts[r["district"]] = self.districts.get(r["district"], 0) + 1
            for c in r.get("cuisine", ()):
                self.cuisines[c] = self.cuisines.get(c, 0) + 1

    def district(self, value):
        """行政區或整個縣市（「新北市」「台中」「新竹縣」都可以）；回傳正規化的名稱。"""
        if not value:
            return None
        folded = fold(value)
        folded = re.sub(r"^馬祖", "連江", LANDMARKS.get(folded, folded)) if "連江縣" in self.cities else LANDMARKS.get(folded, folded)
        for city in self.cities:
            if folded in (city, city[:2]):
                return city
        if any(name.startswith(folded) for name in self.official.values()) and re.fullmatch(r"..[市縣]", folded):
            return folded  # 只要新竹市或新竹縣
        if re.fullmatch(r"..縣", folded) and any(city[:2] == folded[:2] for city in self.cities):
            return next(city for city in self.cities if city[:2] == folded[:2])  # 升格前的「桃園縣」
        if folded in self.official:  # 「大同鄉」在宜蘭，不是台北大同區
            return folded
        # 完整寫法優先；沒寫市名的「大安區」是台北的。先照原樣找：「高雄前鎮」的鎮不是後綴
        for text in (folded, re.sub(r"(?<=..)[區市鎮鄉]$", "", folded)):
            for name in {**self.official, **self.districts}:  # 沒有店的區（永安區）也認得
                full = self.official.get(name, name)
                short = full[:2] + full[3:]
                if text in (name[:-1], full[:-1], short[:-1]):
                    return name
        similar = [n for n in sorted(self.districts) if folded in n or len(self.districts) < 20]
        raise FoodError(f"沒有「{value}」這個行政區。可用整個縣市：{'、'.join(self.cities)}；"
                        + (f"或{'、'.join(similar)}" if similar else "行政區清單見 list_options"))

    def in_place(self, place, district, city=None):
        """place 是 district() 的結果：行政區要相同，縣市名則看區屬於哪裡。"""
        return (not place or place in (district, city, self.city_of.get(district))
                or len(place) == 3 and self.official.get(district, "").startswith(place) and place not in self.districts)

    def cuisine(self, value):
        if not value:
            return None
        if value not in self.cuisines:
            raise FoodError(f"沒有「{value}」這個菜系。可用：{'、'.join(self._ranked(self.cuisines))}。"
                            "找特定菜色可改用 query。")
        return value

    @staticmethod
    def _ranked(counts):
        return sorted(counts, key=lambda k: -counts[k])


def _words(query):
    return [fold(w) for w in re.split(r"\s+", (query or "").strip()) if fold(w)]


def _limit(value):
    return max(1, min(MAX_LIMIT, int(value)))


def _posts_of(r):
    return sorted(r.get("articles", []) + r.get("ptt_posts", []), key=lambda p: p.get("date", ""), reverse=True)


def _price(price):
    if not price:
        return None
    out = {"tier": price["tier"], "range": PRICE_TIERS[price["tier"]], "basis": PRICE_BASIS[price["basis"]],
           "estimated": price["basis"] in ("menu", "type")}
    if price.get("amount"):
        out["about_twd"] = price["amount"]
    if price.get("note"):
        out["about"] = _clean(price["note"], 60)
    return out


def _post(p, index=None):
    out = {"title": _clean(p.get("title")), "url": p.get("url"), "date": p.get("date"),
           "source": "PTT 美食版" if p.get("source") == "ptt" else _clean(p.get("source"), 40)}
    if p.get("source") == "ptt":
        out["author"] = _clean(p.get("author"), 40)
        out["net_push"] = p.get("push_count", 0)
    if p.get("sponsored"):
        out["possibly_sponsored"] = True
    if p.get("roundup"):
        out["covers_many_shops"] = True
    city = p.get("city") or (index.city_of.get(p.get("district")) if index else None)
    if city:
        out["city"] = city
    for key in ("district", "address"):
        if p.get(key):
            out[key] = _clean(p[key], 80)
    if p.get("price"):
        out["price_per_person"] = _price(p["price"])
    if p.get("restaurant_id"):
        out["restaurant_id"] = p["restaurant_id"]
    return out


def _shop(r, distance=None, index=None):
    posts = _posts_of(r)
    score = r.get("score") or {}
    out = {"id": r["id"], "name": _clean(r["name"], 80)}
    if r.get("branch"):
        out["branch"] = _clean(r["branch"], 40)
    if index and index.city_of.get(r.get("district")):
        out["city"] = index.city_of[r["district"]]
    out.update(district=r.get("district"), cuisine=r.get("cuisine", []))
    if r.get("address"):
        out["address"] = _clean(r["address"], 120)
    if distance is not None:
        out["distance_m"] = round(distance)
    if r.get("at") == "near":
        out["location_estimated"] = True
    out["price_per_person"] = _price(r.get("price"))
    if r.get("michelin"):
        guide = r["michelin"]
        out["michelin"] = {"award": MICHELIN[guide["award"]], "guide_year": guide["year"]}
        if guide.get("notice"):
            out["michelin"]["notice"] = guide["notice"]
    if (r.get("info") or {}).get("status"):
        out["status"] = r["info"]["status"]
    out["review_posts"] = len(posts)
    out["review_authors"] = score.get("samples", 0)
    if score.get("ranked"):
        out["score_out_of_5"] = round(score["overall"] * 5, 1)
    out["page"] = SITE + "#" + urllib.parse.quote(r["id"])
    return out


def _envelope(store, index, **body):
    body["data_updated"] = index.meta.get("ptt_updated_at") or index.meta.get("generated_at")
    if store.warning:
        body["warning"] = store.warning
    body["attribution"] = ATTRIBUTION
    return body


def search_restaurants(store, query="", district=None, cuisine=None, latitude=None, longitude=None,
                       radius_m=800, with_reviews_only=False, limit=10, price=None, michelin=None):
    index = store.index()
    district, cuisine, words, limit = index.district(district), index.cuisine(cuisine), _words(query), _limit(limit)
    if (latitude is None) != (longitude is None):
        raise FoodError("latitude 和 longitude 要一起給。")
    near = latitude is not None
    if near and not any(s <= latitude <= n and w <= longitude <= e for s, w, n, e in BOUNDS):
        raise FoodError(f"座標不在涵蓋範圍附近。本資料只有{'、'.join(index.cities)}，請確認 latitude 約 21.9–26.4、"
                        "longitude 約 118.1–122.0。")
    if near and not 50 <= radius_m <= 10_000:
        raise FoodError("radius_m 請給 50 到 10000 公尺。")
    if price is not None and price not in PRICE_TIERS:
        raise FoodError("price 只能是 low（500 元以下）、mid（501–3000 元）或 high（超過 3000 元）。")
    if michelin is not None and michelin not in MICHELIN_FILTERS:
        raise FoodError("michelin 只能是 any（全部）、star（星級）、bib（必比登推介）或 selected（入選，原餐盤）。")
    found, unpriced = [], 0
    for r in index.shops:
        if not index.in_place(district, r.get("district")) or cuisine and cuisine not in r.get("cuisine", ()):
            continue
        award = (r.get("michelin") or {}).get("award")
        if michelin and award not in MICHELIN_FILTERS[michelin]:
            continue
        posts = len(r.get("articles", ())) + len(r.get("ptt_posts", ()))
        if with_reviews_only and not posts:
            continue
        if not all(w in index.shop_text[r["id"]] for w in words):
            continue
        away = None
        if near:
            if r.get("lat") is None:
                continue
            away = distance_m(latitude, longitude, r["lat"], r["lng"])
            if away > radius_m:
                continue
        if price:
            if not r.get("price"):
                unpriced += 1
                continue
            if r["price"]["tier"] != price:
                continue
        authors = (r.get("score") or {}).get("samples", 0)
        filled = sum(bool(r.get(k)) for k in ("cuisine", "opening_hours", "address", "phone", "website"))
        order = (away,) if near else (-authors, -posts, bool(r.get("chain")), -filled)
        found.append((order, r["id"], r, away))
    found.sort(key=lambda f: f[:2])
    body = {"total": len(found), **({"excluded_price_unknown": unpriced} if price else {}),
            "restaurants": [_shop(r, away, index) for _o, _i, r, away in found[:limit]]}
    if not found:
        body["hint"] = "沒有符合的店。很多店 OpenStreetMap 沒收錄，可改用 search_food_posts 找食記，或放寬條件。"
    return _envelope(store, index, **body)


def get_restaurant(store, restaurant_id):
    index = store.index()
    r = index.by_id.get((restaurant_id or "").strip())
    if r is None:
        raise FoodError(f"找不到 id「{restaurant_id}」。id 長得像 node-123456，請先用 search_restaurants 取得。")
    out = _shop(r, index=index)
    for key in ("phone", "website", "opening_hours"):
        if r.get(key):
            out[key] = _clean(r[key], 300)
    info = r.get("info") or {}
    if info.get("reserve") in RESERVE:  # 之後新增的值，舊版直接略過
        out["reservation"] = RESERVE[info["reserve"]]
    if info.get("booking_url"):
        out["booking_url"] = info["booking_url"]
    if info.get("checked"):
        out["checked"] = {"date": info["checked"], "sources": info.get("sources", {})}
    if r.get("lat") is not None:
        out["latitude"], out["longitude"] = r["lat"], r["lng"]
    place = index.official.get(r.get("district"), r.get("district", ""))
    where = " ".join(filter(None, (r["name"], r.get("branch"), r.get("address") or place)))
    out["google_maps"] = "https://www.google.com/maps/search/?api=1&query=" + urllib.parse.quote(where)
    if r.get("at"):
        out["source_note"] = ("OpenStreetMap 還沒收錄這家店，店名與地址依食記整理，座標由"
                              + ("附近的門牌推估，可能差上百公尺。" if r["at"] == "near" else "門牌資料查得。"))
    if r.get("cuisine_guessed"):
        out["cuisine_note"] = "菜系由店名推定"
    out["reviews"] = [_post(p, index) for p in _posts_of(r)]
    return _envelope(store, index, restaurant=out,
                     note="營業時間是 OpenStreetMap 格式（Mo=週一…Su=週日），可能過時；沒寫星期代表來源未說明公休日；有 checked 的店是在該日期對照來源查證的。出發前請向店家確認。")


MAX_PICK_ROWS = 50  # 一次回好幾區時的總家數上限，再多會超過用戶端能收的長度
PICKS_NOTE = ("排序依米其林獎項與近一年寫過的作者人數，不是評分，本站也沒有試吃；星級每區最多 3 家，"
              "近一年沒人寫過的米其林餐廳每區最多 4 家，第 3 家起排在有兩位作者寫過的店之後。地圖標示為連鎖品牌的店、咖啡店、"
              "甜點店與疑似業配的食記不列入。review_authors 是 0 的店只依米其林列入，是 1 的店依據較少。出發前請向店家確認。")


def recommend_restaurants(store, district=None, limit=None):
    """各區推薦；一次回好幾區時每區只列前幾家，總數不超過 MAX_PICK_ROWS。沒給地區時只回各區有幾家。"""
    index = store.index()
    if not index.picks:
        raise FoodError("目前的資料沒有各區推薦，請改用 search_restaurants。")
    if not district:
        return _envelope(store, index, available={city: {d: len(items) for d, items in districts.items() if items}
                                                  for city, districts in index.picks.items()},
                         no_picks=[d for districts in index.picks.values() for d, items in districts.items() if not items],
                         hint="這是各區推薦的家數；請給 district（一個行政區，或整個縣市）再查一次，才會列出餐廳。")
    place = index.district(district)
    areas = {d: items for city, districts in index.picks.items() for d, items in districts.items()
             if index.in_place(place, d, city)}
    if not areas:
        raise FoodError(f"各區推薦目前只有{'、'.join(index.picks)}，沒有「{district}」。"
                        "可改用 search_restaurants（with_reviews_only 或 michelin）。")
    empty = [d for d, items in areas.items() if not items]
    limit = max(1, min(10, int(limit))) if limit is not None else 10 if len(areas) == 1 else 3
    if len(areas) > 1:
        limit = min(limit, max(1, MAX_PICK_ROWS // max(1, len(areas) - len(empty))))
    posts = {p["url"]: p for p in index.posts}

    def row(rank, item):
        shop = index.by_id.get(item.get("id"))
        out = {"rank": rank, "name": _clean(item["name"], 80)}
        if shop:
            full = _shop(shop, index=index)
            out.update({k: full[k] for k in ("id", "cuisine", "address", "michelin", "price_per_person", "page") if k in full})
        else:
            out.update(on_map=False, address=None)
        if item.get("kind"):
            out["known_for"] = _clean(item["kind"], 40)
        if item.get("address"):
            out["address"] = _clean(item["address"], 120)
        if not out.get("price_per_person"):
            out["price_per_person"] = _price(item.get("price"))
        out["review_authors"] = item.get("authors", 0)
        found = [posts[u] for u in item.get("posts", ()) if u in posts][:3 if len(areas) == 1 else 1]
        out["reviews"] = [{k: v for k, v in _post(p, index).items() if k in ("title", "url", "date", "source")} for p in found]
        if item.get("note"):
            out["note"] = _clean(item["note"], 120)
        return out

    body = {"recommendations": [{"district": d, "restaurants": [row(i + 1, x) for i, x in enumerate(items[:limit])]}
                                for d, items in areas.items() if items], "note": PICKS_NOTE}
    outside = [city for city, districts in index.picks.items() if set(districts) & set(areas)
               and not any(r.get("michelin") and index.city_of.get(r.get("district")) == city for r in index.shops)]
    if outside:
        body["note"] += f"米其林指南沒有涵蓋{'、'.join(outside)}，這裡只依近一年寫過的作者人數排序。"
    if empty:
        body["no_picks"] = {"districts": empty, "reason": "目前沒有能確認店家的單店食記，也沒有列入推薦的米其林餐廳；"
                            "可改用 search_restaurants。"}
    if len(areas) > 1 and limit < 10:
        body["hint"] = f"一次列好幾區時每區只列前 {limit} 家（回覆長度有限）；給 district 可看該區完整推薦。"
    return _envelope(store, index, **body)


def search_food_posts(store, query="", district=None, source="all", since_days=365,
                      exclude_sponsored=False, limit=10, price=None, today=None):
    index = store.index()
    district, words, limit = index.district(district), _words(query), _limit(limit)
    if source not in ("all", "ptt", "blog"):
        raise FoodError("source 只能是 all、ptt 或 blog。")
    if not 1 <= since_days <= 365:
        raise FoodError("since_days 請給 1 到 365；資料只保留近一年。")
    if price is not None and price not in PRICE_TIERS:
        raise FoodError("price 只能是 low（500 元以下）、mid（501–3000 元）或 high（超過 3000 元）。")
    oldest = ((today or date.today()) - timedelta(days=since_days)).isoformat()
    found = []
    for p in index.posts:
        city = p.get("city") or index.city_of.get(p.get("district"))
        if (p.get("date") or "") < oldest or not index.in_place(district, p.get("district"), city):
            continue
        if source != "all" and (p.get("source") == "ptt") != (source == "ptt"):
            continue
        if exclude_sponsored and p.get("sponsored"):
            continue
        if price and (p.get("price") or {}).get("tier") != price:
            continue
        text = fold(" ".join(str(p.get(k) or "") for k in ("title", "city", "address", "district", "source", "author")) + " " + index.nickname.get(p.get("city"), ""))
        if all(w in text for w in words):
            found.append(p)
    body = {"total": len(found), "posts": [_post(p, index) for p in found[:limit]]}
    if district in ("新竹市", "新竹縣", "嘉義市", "嘉義縣"):  # 市與縣合在一起的地區
        name = district[:2]
        vague = sum(p.get("city") == f"{name}縣市" and not p.get("district") for p in index.posts)
        body["note"] = f"另有 {vague} 篇標題只寫「{name}」、分不出市或縣，沒有列入；district 改用「{name}縣市」可一起找。"
    if not found:
        body["hint"] = "沒有符合的食記。只能搜尋標題、地址與來源，不含內文；試試更短的關鍵字或拿掉行政區。"
    return _envelope(store, index, **body)


def list_options(store):
    index = store.index()
    ptt = sum(p.get("source") == "ptt" for p in index.posts)
    return _envelope(
        store, index, restaurants=len(index.shops), cities=index.cities,
        districts=dict(sorted(index.districts.items(), key=lambda kv: -kv[1])),
        cuisines={k: index.cuisines[k] for k in index._ranked(index.cuisines)},
        post_sources=[{"name": "PTT 美食版", "posts": ptt}]
        + [{"name": b["name"], "url": b["url"], "posts": b["posts"]} for b in index.meta.get("blogs", [])],
        price_per_person={k: {"range": v, "restaurants": sum((r.get("price") or {}).get("tier") == k for r in index.shops),
                              "posts": sum((p.get("price") or {}).get("tier") == k for p in index.posts)}
                          for k, v in PRICE_TIERS.items()},
        michelin={"guide_year": (index.meta.get("michelin") or {}).get("year"),
                  **{label: sum((r.get("michelin") or {}).get("award") == key for r in index.shops)
                     for key, label in MICHELIN.items()}},
        restaurants_updated=index.meta.get("osm_updated_at"), site=SITE)
