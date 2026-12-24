"""部落格食記收集器：WordPress 公開 REST API 或 RSS。

合規原則（見 docs/DATA_POLICY.md）：
- 來源清單在 data/blogs.json，逐站看過 robots.txt 與轉載聲明才加入；每次抓取前再查一次 robots.txt。
- 內文只在記憶體中用來找店家事實（地址、電話、每人費用、是否業配），不保存、不輸出。
- 每個請求間隔 2 秒；第一次回溯一年，之後只抓新文章。
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape

from .. import addresses, prices
from ..extract import OTHER_CITIES, classify_scope

USER_AGENT = "taipei-food-tool/0.1 (+https://github.com/co2water/taipei-food-tool)"
DELAY_SECONDS = 2.0
PAGE_SIZE = 100
MAX_PAGES = 15
FACTS_VERSION = 5  # derive() 抽取的欄位有增減時加一，快取會重新回溯一年
TAIPEI_TZ = timezone(timedelta(hours=8))
CONTENT_TAG = "{http://purl.org/rss/1.0/modules/content/}encoded"

ROUNDUP_RE = re.compile(
    r"懶人包|總整理|大集錦|排行榜|攻略|這樣吃|美食地圖|口袋名單|必吃清單|特輯|TOP\s*\d+|"
    r"\d{1,3}\s*(?:家|間|攤|大|選)(?!店|門市)", re.I)
SPONSORED_RE = re.compile(
    r"業配|合作文|廠商(?:提供|邀約|合作)|店家(?:提供|邀約|邀請)|體驗邀約|邀約(?:體驗|試吃|文)|"
    r"試吃(?:邀約|邀請|體驗)|本文(?:為|與).{0,8}合作|感謝.{0,10}邀請|sponsored", re.I)


class RobotsDisallowed(RuntimeError):
    pass


def _get(url, timeout=60):
    url = urllib.parse.quote(url, safe=":/?&=%[]")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8-sig", errors="replace")


def robots_allows(robots_text, url, agent=USER_AGENT):
    """標準函式庫的解析器不認得萬用字元，所以另外比對「Disallow: /*/feed/」這類規則。"""
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(robots_text.splitlines())
    if not parser.can_fetch(agent, url):
        return False
    path = urllib.parse.urlsplit(url)
    target = path.path + (f"?{path.query}" if path.query else "")
    applies, in_agents = False, False
    for line in robots_text.splitlines():
        key, _, value = line.split("#")[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            applies = value == "*" or (applies and in_agents)
            in_agents = True
            continue
        in_agents = False
        if key == "disallow" and applies and "*" in value:
            pattern = re.escape(value).replace(r"\*", ".*").replace(r"\$", "$")
            if re.match(pattern, target):
                return False
    return True


def _plain(html):
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html or "", flags=re.S | re.I)
    html = re.sub(r"<(?:br|/p|/li|/h\d|/div|/td)\b[^>]*>", "\n", html, flags=re.I)
    text = unescape(re.sub(r"<[^>]+>", " ", html))
    # 「台<span>南市」：標籤把市名切成兩半，接回來才認得出地址
    return re.sub(r"(?<=[台臺])[ \xa0]+(?=[北中南]市)|(?<=高)[ \xa0]+(?=雄市)|(?<=新)[ \xa0]+(?=北市)", "", text)


def derive(title, url, day, body, blog, categories=()):
    """由標題與內文推出要保存的欄位；內文用完即丟。"""
    title = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", title or ""))).strip()
    text = _plain(body)
    found = addresses.find_addresses(text)
    unique = {a["key"]: a for a in found}
    roundup = bool(ROUNDUP_RE.search(title)) or len(unique) >= 4
    main = None if roundup else addresses.main_address(text, found)
    place = re.match(r"\s*[\[【]([^\]】]{2,4})[\]】]", title)
    if place and place[1] in OTHER_CITIES:  # 「[南投]…」：內文的門牌是別家分店
        main, scope = None, "outside"
    elif main:
        scope = main["city"]
    elif addresses.labelled_outside(text):
        scope = "outside"
    else:
        scope = classify_scope(title, "")
    post = {
        "title": title, "url": url, "date": day, "source": blog["name"], "author": blog["name"],
        "scope": scope,
        "sponsored": bool(SPONSORED_RE.search(f"{title}\n{text}"))
        or bool(set(categories) & set(blog.get("sponsored_categories", ()))),
    }
    if roundup:
        post["roundup"] = True
    if main:
        post["address"], post["district"] = main["text"], main["district"]
    if not roundup:
        phones = addresses.find_phones(text)
        if len(phones) == 1:  # 多個電話時分不出哪一個是這家店的
            post["phone"] = phones[0]
        price = prices.extract(title, text)
        if price:
            post["price"] = price
    return post


def parse_wordpress(payload, blog):
    items = json.loads(payload.strip())
    if not isinstance(items, list):
        raise ValueError("REST API 回應不是文章清單")
    return [derive(i["title"]["rendered"], i["link"], i["date"][:10],
                   i.get("content", {}).get("rendered", ""), blog, i.get("categories", ()))
            for i in items]


def parse_rss(xml_text, blog):
    posts = []
    for item in ET.fromstring(xml_text.strip().encode("utf-8")).findall("channel/item"):
        day = parsedate_to_datetime(item.findtext("pubDate")).astimezone(TAIPEI_TZ)
        body = item.findtext(CONTENT_TAG) or item.findtext("description") or ""
        posts.append(derive(item.findtext("title"), (item.findtext("link") or "").strip(),
                            day.date().isoformat(), body, blog))
    return posts


def _feeds(blog):
    feed = blog.get("feed")
    return list(feed) if isinstance(feed, list) else [feed]


def page_url(blog, since, page, feed=None, size=PAGE_SIZE):
    if blog["type"] == "rss":
        feed = feed or _feeds(blog)[0]
        return feed if page == 1 else f"{feed}?paged={page}"
    query = (f"per_page={size}&page={page}&after={since}T00:00:00"
             "&_fields=id,date,link,title,content,categories")
    if blog.get("category"):
        category = blog["category"]
        terms = ",".join(map(str, category)) if isinstance(category, list) else category
        query += f"&categories[terms]={terms}&categories[include_children]=true"
    return f"https://{blog['host']}/wp-json/wp/v2/posts?{query}"


def _wordpress_page(blog, since, page, get, sleep, size=PAGE_SIZE):
    """回傳 (一頁文章, 這頁原本有幾篇)。

    有的站會把廣告碼插進 JSON，壞一篇就整頁讀不了：改抓更小的頁，只跳過壞的那篇。
    回應根本不是文章清單（防護機制的網頁）時拋 ValueError，算這個站抓取失敗。
    """
    payload = get(page_url(blog, since, page, size=size)).strip()
    try:
        posts = parse_wordpress(payload, blog)
        return posts, len(posts)
    except json.JSONDecodeError:
        if not payload.startswith("["):
            raise ValueError("REST API 回應不是 JSON") from None
        if size == 1:
            return [], 1
    posts, total, smaller = [], 0, size // 10
    for part in range(10):
        sleep(DELAY_SECONDS)
        try:
            found, count = _wordpress_page(blog, since, (page - 1) * 10 + part + 1, get, sleep, smaller)
        except urllib.error.HTTPError as err:
            if err.code != 400:  # WordPress 超過最後一頁時回 400
                raise
            break
        posts, total = posts + found, total + count
    if not posts and size == PAGE_SIZE:
        raise ValueError("整頁文章都無法解析")
    return posts, total


def fetch_posts(blog, since, get=_get, sleep=time.sleep):
    """抓 since（ISO 日期）之後的文章。robots.txt 不允許時拋 RobotsDisallowed。"""
    try:
        robots = get(f"https://{blog['host']}/robots.txt")
    except urllib.error.HTTPError as err:
        if err.code not in (404, 410):  # 沒有 robots.txt 視為允許，其他錯誤不硬抓
            raise
        robots = ""
    feeds = _feeds(blog) if blog["type"] == "rss" else [None]
    if not all(robots_allows(robots, page_url(blog, since, 1, feed)) for feed in feeds):
        raise RobotsDisallowed(blog["host"])
    posts = {}
    for feed in feeds:  # RSS 可有多個標籤（台北美食、新北市美食），同一篇只留一次
        for page in range(1, MAX_PAGES + 1):
            sleep(DELAY_SECONDS)
            if blog["type"] == "rss":
                found = parse_rss(get(page_url(blog, since, page, feed)), blog)
                full = bool(found) and min(p["date"] for p in found) >= since
            else:
                try:
                    found, count = _wordpress_page(blog, since, page, get, sleep)
                except urllib.error.HTTPError as err:
                    if err.code == 400 and page > 1:  # 上一頁剛好是最後一頁
                        break
                    raise
                full = count >= PAGE_SIZE
            posts.update((p["url"], p) for p in found if p["date"] >= since)
            if not full:
                break
    return list(posts.values())
