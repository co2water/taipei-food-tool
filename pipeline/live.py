"""真實資料收集：帶本機快取，來源失敗時沿用上一版，不產出半成品。

- OSM：預設 7 天才重抓一次全台北店家。
- PTT：第一次回溯近一年的「台北」搜尋結果（約十多頁、每頁間隔 2 秒），
  之後每天只抓到「整頁都看過」為止。
快取在 data/.cache/（.gitignore 排除），GitHub Actions 用 actions/cache 保存，
不 commit 進 repo。PTT 只存標題／日期／作者 ID／推文數／連結。
"""
from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
import urllib.error
from datetime import date, timedelta
from pathlib import Path

from .collectors import blogs, osm, ptt

OSM_MAX_AGE_DAYS = 7
OSM_MIN_POIS = 5000  # 台北市實際約 1.4 萬家；遠低於此視為回應不完整
PTT_MAX_PAGES = 20
PTT_KEEP_DAYS = 365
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


def collect_osm(cache_dir, today=None, fetch=osm.fetch_city_restaurants):
    """回傳 (pois, 資料日期)。抓取失敗時沿用舊快取；連舊快取都沒有才拋錯。"""
    today = today or date.today()
    path = Path(cache_dir) / "osm.json"
    cached = _read(path)
    if cached:
        age = (today - date.fromisoformat(cached["fetched_at"])).days
        if 0 <= age < OSM_MAX_AGE_DAYS:
            return cached["pois"], cached["fetched_at"]
    try:
        pois = fetch()
        if len(pois) < OSM_MIN_POIS:
            raise ValueError(f"只取得 {len(pois)} 家，回應可能不完整")
    except (OSError, ValueError) as err:
        if not cached:
            raise
        print(f"OSM 抓取失敗（{err}），沿用 {cached['fetched_at']} 的資料", file=sys.stderr)
        return cached["pois"], cached["fetched_at"]
    _write(path, {"fetched_at": today.isoformat(), "pois": pois})
    return pois, today.isoformat()


def collect_ptt(cache_dir, today=None, fetch=ptt.fetch_board_search,
                max_pages=PTT_MAX_PAGES):
    """回傳 (近一年食記類文章, 最後成功抓取日)。失敗時沿用快取，沒有快取就回空清單。"""
    today = today or date.today()
    path = Path(cache_dir) / "ptt.json"
    cached = _read(path) or {"fetched_at": None, "complete": False, "posts": []}
    oldest = (today - timedelta(days=PTT_KEEP_DAYS)).isoformat()
    posts = {p["url"]: p for p in cached["posts"]}
    complete, fetched_at = cached["complete"], cached["fetched_at"]
    try:
        for page in range(1, max_pages + 1):
            try:
                found = fetch("台北", page=page)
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
    except (OSError, ValueError) as err:
        print(f"PTT 抓取失敗（{err}），沿用 {cached['fetched_at'] or '空'} 的資料", file=sys.stderr)
    kept = sorted((p for p in posts.values() if (p["date"] or "") >= oldest),
                  key=lambda p: p["date"], reverse=True)
    _write(path, {"fetched_at": fetched_at, "complete": complete, "posts": kept})
    return [dict(p) for p in kept if p["is_review"]], fetched_at


def collect_blogs(cache_dir, today=None, config=BLOGS_PATH, fetch=blogs.fetch_posts):
    """回傳 (近一年文章, 各來源狀態)。某站失敗只影響該站，並沿用它的舊資料。"""
    today = today or date.today()
    path = Path(cache_dir) / "blogs.json"
    cached = _read(path) or {}
    oldest = (today - timedelta(days=PTT_KEEP_DAYS)).isoformat()
    collected, kept_all, status = {}, [], []
    for blog in json.loads(Path(config).read_text(encoding="utf-8"))["blogs"]:
        old = cached.get(blog["host"]) or {"fetched_at": None, "posts": []}
        since = oldest
        if old["fetched_at"] and old.get("facts") == blogs.FACTS_VERSION:
            last = date.fromisoformat(old["fetched_at"]) - timedelta(days=BLOG_OVERLAP_DAYS)
            since = max(oldest, last.isoformat())
        posts, fetched_at, facts = {p["url"]: p for p in old["posts"]}, old["fetched_at"], old.get("facts")
        try:
            posts.update({p["url"]: p for p in fetch(blog, since)})
            fetched_at, facts = today.isoformat(), blogs.FACTS_VERSION
        except blogs.RobotsDisallowed:
            print(f"{blog['host']} 的 robots.txt 已不允許抓取，停用並移除其文章", file=sys.stderr)
            posts, fetched_at = {}, None
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as err:
            print(f"{blog['host']} 抓取失敗（{type(err).__name__}: {str(err)[:80]}），"
                  f"沿用 {fetched_at or '空'} 的資料", file=sys.stderr)
        kept = sorted((p for p in posts.values() if p["date"] >= oldest),
                      key=lambda p: p["date"], reverse=True)
        collected[blog["host"]] = {"fetched_at": fetched_at, "facts": facts, "posts": kept}
        kept_all += [dict(p) for p in kept]
        status.append({"name": blog["name"], "url": f"https://{blog['host']}/",
                       "updated_at": fetched_at,
                       "posts": sum(p["taipei_scope"] == "taipei" for p in kept)})
    _write(path, collected)  # 不在設定檔裡的來源會一併從快取移除
    return kept_all, status
