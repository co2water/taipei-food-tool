"""真實資料收集：帶本機快取，來源失敗時沿用上一版，不產出半成品。

- OSM：每個城市滿 7 天才重抓一次全部店家（分開抓、分開快取）。
- PTT：第一次回溯近一年各城市與大區的搜尋結果（每頁間隔 2 秒），
  之後每天只抓到「整頁都看過」為止。
快取在 data/.cache/（.gitignore 排除），GitHub Actions 用 actions/cache 保存，
不 commit 進 repo。PTT 只存標題／日期／作者 ID／推文數／連結。
"""
from __future__ import annotations

import http.client
import json
import re
import sys
import xml.etree.ElementTree as ET
import zlib
import urllib.error
from datetime import date, timedelta
from pathlib import Path

from .cities import CITIES
from .collectors import blogs, osm, ptt
from .extract import classify_scope

OSM_MAX_AGE_DAYS = 7
# 遠低於此視為回應不完整（2026-12 實測的一半左右）
OSM_MIN_POIS = {"臺北市": 5000, "新北市": 3500, "桃園市": 1900, "新竹市": 500, "新竹縣": 450, "臺中市": 3500,
                "臺南市": 1600, "高雄市": 1500, "宜蘭縣": 350, "花蓮縣": 500,
                "基隆市": 230, "苗栗縣": 270, "南投縣": 500, "屏東縣": 500,
                "彰化縣": 800, "雲林縣": 220, "嘉義市": 330, "嘉義縣": 250, "臺東縣": 350,
                "澎湖縣": 55, "金門縣": 60, "連江縣": 45}
# PTT 標題多半寫「新北板橋」，但也有只寫「三重」「竹北」的，大區各搜一次
PTT_QUERIES = ("台北", "新北", "板橋", "三重", "中和", "永和", "新莊", "新店", "土城", "蘆洲",
               "汐止", "淡水", "林口", "樹林", "桃園", "中壢", "新竹", "竹北", "台中", "台南", "高雄", "宜蘭", "羅東", "礁溪", "花蓮",
               "基隆", "苗栗", "頭份", "南投", "屏東", "墾丁",
               "彰化", "員林", "雲林", "斗六", "嘉義", "台東", "澎湖", "金門", "馬祖")
PTT_MAX_PAGES = 20
PTT_KEEP_DAYS = 365
FETCH_ERRORS = (OSError, ValueError, http.client.HTTPException, EOFError, zlib.error)  # 斷線、逾時、內容不完整
BLOG_OVERLAP_DAYS = 3  # 增量抓取往回重疊幾天，接住晚發布或改期的文章
BLOGS_PATH = Path(__file__).resolve().parent.parent / "data" / "blogs.json"


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def collect_osm(cache_dir, today=None, fetch=osm.fetch_city_restaurants, city="taipei"):
    """回傳 (pois, 資料日期)。抓取失敗時沿用舊快取；連舊快取都沒有才拋錯。"""
    today = today or date.today()
    path = Path(cache_dir) / ("osm.json" if city == "taipei" else f"osm-{city}.json")
    cached = _read(path)
    if cached:
        age = (today - date.fromisoformat(cached["fetched_at"])).days
        if 0 <= age < OSM_MAX_AGE_DAYS:
            return cached["pois"], cached["fetched_at"]
    try:
        pois = []
        for name in CITIES[city]["osm_names"]:
            found = fetch(name)
            if len(found) < OSM_MIN_POIS[name]:
                raise ValueError(f"{name}只取得 {len(found)} 家，回應可能不完整")
            pois += found
    except FETCH_ERRORS as err:
        if not cached:
            raise
        print(f"OSM 抓取失敗（{err}），沿用 {cached['fetched_at']} 的資料", file=sys.stderr)
        return cached["pois"], cached["fetched_at"]
    _write(path, {"fetched_at": today.isoformat(), "pois": pois})
    return pois, today.isoformat()


def collect_osm_all(cache_dir, today=None, fetch=osm.fetch_city_restaurants):
    """各城市店家合併；資料日期取最舊的一市。

    某市從沒抓成功過（剛加入、又碰上 Overpass 故障）時先略過它，不拖累其他城市的每日更新；
    全部沒有資料才拋錯。
    """
    pois, dates, error = [], [], None
    for city in CITIES:
        try:
            found, fetched_at = collect_osm(cache_dir, today=today, fetch=fetch, city=city)
        except FETCH_ERRORS as err:
            print(f"{CITIES[city]['name']} OSM 沒有任何資料（{err}），這次先略過", file=sys.stderr)
            error = err
            continue
        pois += [p for p in found if not osm.CLOSED_RE.search(p["name"])]  # 快取裡可能還有
        dates.append(fetched_at)
    if not dates:
        raise error
    return pois, min(dates)


def collect_ptt(cache_dir, today=None, fetch=ptt.fetch_board_search,
                max_pages=PTT_MAX_PAGES, query="台北"):
    """回傳 (近一年食記類文章, 最後成功抓取日)。失敗時沿用快取，沒有快取就回空清單。"""
    today = today or date.today()
    path = Path(cache_dir) / ("ptt.json" if query == "台北" else f"ptt-{query}.json")
    cached = _read(path) or {"fetched_at": None, "complete": False, "posts": []}
    oldest = (today - timedelta(days=PTT_KEEP_DAYS)).isoformat()
    posts = {p["url"]: p for p in cached["posts"]}
    complete, fetched_at = cached["complete"], cached["fetched_at"]
    try:
        for page in range(1, max_pages + 1):
            try:
                found = fetch(query, page=page)
            except urllib.error.HTTPError as err:
                if err.code == 404 and page > 1:  # 已超過最後一頁
                    complete = True
                    break
                raise
            known = bool(found) and all(p["url"] in posts for p in found)
            posts.update({p["url"]: p for p in found})
            if not found or min(p["date"] or "9999" for p in found) < oldest:
                complete = True
                break
            if complete and known:
                break
        fetched_at = today.isoformat()
    except FETCH_ERRORS as err:
        print(f"PTT 抓取失敗（{err}），沿用 {cached['fetched_at'] or '空'} 的資料", file=sys.stderr)
    kept = sorted((p for p in posts.values() if (p["date"] or "") >= oldest),
                  key=lambda p: p["date"], reverse=True)
    _write(path, {"fetched_at": fetched_at, "complete": complete, "posts": kept})
    # 轉錄到本板的食記標題是「Fw: [食記] …」；舊快取裡的 is_review 是 False，所以重新判斷
    return [dict(p, title=re.sub(r"^\s*Fw:\s*", "", p["title"])) for p in kept
            if p["is_review"] or ptt.is_food_review(p["title"])], fetched_at


def collect_ptt_all(cache_dir, today=None, fetch=ptt.fetch_board_search, queries=PTT_QUERIES):
    """各搜尋詞的結果合併去重；抓取日取成功抓過的詞裡最舊的。"""
    posts, dates = {}, []
    for query in queries:
        found, fetched_at = collect_ptt(cache_dir, today=today, fetch=fetch, query=query)
        posts.update((p["url"], p) for p in found)
        dates.append(fetched_at)
    known = [d for d in dates if d]
    return sorted(posts.values(), key=lambda p: p["date"] or "", reverse=True), min(known, default=None)


def _checked_at(entry):
    """這份資料反映網站哪一天的狀況：抓到文章的日期，或 robots.txt 不允許的日期。"""
    return entry.get("refused_at") or entry["fetched_at"] or ""


def collect_blogs(cache_dir, today=None, config=BLOGS_PATH, fetch=blogs.fetch_posts, shared=None, pick=None):
    """回傳 (近一年文章, 各來源狀態)。某站失敗只影響該站，並沿用它的舊資料。

    shared：pipeline.local_blogs 在自己電腦上收集好的結果檔。標了 "collect": "local" 的站
    不接受雲端主機連線，有這個檔時直接採用，不再去連。標了 "both" 的站時好時壞：照常去連，
    這個檔比快取新時拿它當底，連不上就用它。任一邊看到 robots.txt 不允許，就記下日期（refused_at），
    比那天舊的資料不會再被拿來用。pick：只處理符合條件的站。
    """
    handed_over = _read(Path(shared)) if shared else None
    today = today or date.today()
    path = Path(cache_dir) / "blogs.json"
    cached = _read(path) or {}
    oldest = (today - timedelta(days=PTT_KEEP_DAYS)).isoformat()
    collected, kept_all, status = {}, [], []
    for blog in json.loads(Path(config).read_text(encoding="utf-8"))["blogs"]:
        if pick and not pick(blog):
            continue
        handed = (handed_over or {}).get(blog["host"])
        local = handed if blog.get("collect") == "local" else None
        old = local or cached.get(blog["host"]) or {"fetched_at": None, "posts": []}
        if blog.get("collect") == "both" and handed and _checked_at(handed) > _checked_at(old):  # 同一天時用快取
            old = handed
        for post in old["posts"]:  # 0.5 以前的快取欄位叫 taipei_scope，當時新北一律算範圍外
            if "taipei_scope" in post:
                post["scope"] = post.pop("taipei_scope")
                if post["scope"] != "taipei" and classify_scope(post["title"]) == "new_taipei":
                    post["scope"] = "new_taipei"
        since = oldest
        # refetch：分類有增加的那一天。快取不比它新，就整年重抓一次，否則新分類只會有最近幾天的文章
        if old["fetched_at"] and old.get("facts") == blogs.FACTS_VERSION and old["fetched_at"] > blog.get("refetch", ""):
            last = date.fromisoformat(old["fetched_at"]) - timedelta(days=BLOG_OVERLAP_DAYS)
            since = max(oldest, last.isoformat())
        posts, fetched_at, facts = {p["url"]: p for p in old["posts"]}, old["fetched_at"], old.get("facts")
        refused_at = old.get("refused_at")
        try:
            if local is None:
                full = since == oldest and (blog.get("type") == "wordpress" or "old_id" in blog)
                # 整年重抓拿到的比快取少兩成以上，當作抓取失敗，不要用它取代快取
                limit = {"at_least": sum(p["date"] >= oldest for p in old["posts"]) * 4 // 5 - 5} if full else {}
                fresh = {p["url"]: p for p in fetch(blog, since, **limit)}
                if full:  # 整年重抓：這次沒收的（重新上架的舊文、作者刪掉的），快取裡的也要拿掉
                    posts = {}
                posts.update(fresh)
                fetched_at, facts, refused_at = today.isoformat(), blogs.FACTS_VERSION, None
        except blogs.RobotsDisallowed:
            print(f"{blog['host']} 的 robots.txt 已不允許抓取，停用並移除其文章", file=sys.stderr)
            posts, fetched_at, refused_at = {}, None, today.isoformat()
        except (*FETCH_ERRORS, KeyError, TypeError, ET.ParseError) as err:
            print(f"{blog['host']} 抓取失敗（{type(err).__name__}: {str(err)[:80]}），"
                  f"沿用 {fetched_at or '空'} 的資料", file=sys.stderr)
        kept = sorted((p for p in posts.values() if p["date"] >= oldest),
                      key=lambda p: p["date"], reverse=True)
        collected[blog["host"]] = {"fetched_at": fetched_at, "facts": facts, "posts": kept}
        if refused_at:
            collected[blog["host"]]["refused_at"] = refused_at
        kept_all += blogs.drop_repeated_prices([dict(p) for p in kept])
        status.append({"name": blog["name"], "url": f"https://{blog['host']}/",
                       "updated_at": fetched_at,
                       "posts": sum(p.get("scope") in CITIES for p in kept)})
    _write(path, collected)  # 不在設定檔裡的來源會一併從快取移除
    return kept_all, status
