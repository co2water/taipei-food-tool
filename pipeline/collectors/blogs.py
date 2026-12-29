"""部落格食記收集器：WordPress 公開 REST API 或 RSS。

合規原則（見 docs/DATA_POLICY.md）：
- 來源清單在 data/blogs.json，逐站看過 robots.txt 與轉載聲明才加入；每次抓取前再查一次 robots.txt。
- 內文只在記憶體中用來找店家事實（地址、電話、每人費用、是否業配），不保存、不輸出。
- 每個請求間隔 2 秒；第一次回溯一年，之後只抓新文章。
"""
from __future__ import annotations

import gzip
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape

from .. import addresses, prices
from ..cities import CITY_PREFIX, city_of
from ..extract import classify_scope
from ..locate import district_in_title

USER_AGENT = "taipei-food-tool/0.1 (+https://github.com/co2water/taipei-food-tool)"
DELAY_SECONDS = 2.0
MAX_DELAY_SECONDS = 60
PAGE_SIZE = 100
MAX_PAGES = 30
OLD_POST_DAYS = 425  # 一年再加兩個月：草稿放一陣子才發布的不算舊文
FACTS_VERSION = 13  # derive() 抽取的欄位有增減時加一，快取會重新回溯一年
TAIPEI_TZ = timezone(timedelta(hours=8))
CONTENT_TAG = "{http://purl.org/rss/1.0/modules/content/}encoded"

ROUNDUP_RE = re.compile(
    r"懶人包|總整理|大集錦|排行榜|這樣吃|美食地圖|口袋名單|必吃[清名]單|特輯|TOP\s*\d+|"
    r"\d{1,3}\s*(?:家|間|攤|大|選)(?!店|門市)", re.I)
SPONSORED_RE = re.compile(
    r"業配|合作文|廠商(?:提供|邀約|合作)|店家(?:提供|邀約|邀請)|體驗邀約|邀約(?:體驗|試吃|文)|"
    r"試吃(?:邀約|邀請|體驗)|本文(?:為|與).{0,8}合作|[本此][篇文]{1,2}(?:為|是|屬)邀約|感謝.{0,10}邀請|sponsored", re.I)


class RobotsDisallowed(RuntimeError):
    pass


def _get(url, timeout=60):
    url = urllib.parse.quote(url, safe=":/?&=%[]")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":  # 一頁文章壓縮後只剩五分之一
            body = gzip.decompress(body)
    return body.decode("utf-8-sig", errors="replace")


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
    named, district = classify_scope(title, ""), district_in_title(title)
    own = addresses.labelled(text, found)
    listed = len(unique) >= 4 and not (len(own) == 1 and named == own[0]["city"])  # 介紹一家店、文末附各分店門牌的不算
    # 「停車攻略」「菜單全攻略」多半只寫一家店：全文只有一個門牌時當成單店
    roundup = bool(ROUNDUP_RE.search(title)) or "攻略" in title and len(unique) != 1 or listed
    main = None if roundup else addresses.main_address(text, found, None if named == "taipei" else named, district)  # 外圍的店也常標「台北美食」
    area = None if roundup or main else addresses.labelled_place(text)
    place = re.match(r"\s*[\[【]([^\]】]{2,4})[\]】]", title)
    if main and place and CITY_PREFIX.get(place[1], main["city"]) not in (main["city"], "taipei"):
        main, area, scope = None, None, CITY_PREFIX[place[1]]  # 「[彰化]…」：內文的門牌是別家分店；「[台北]」常連新北一起寫，仍看門牌
    elif main:
        scope = main["city"]
    elif area:
        scope = city_of(area)
    else:
        scope = named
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
    elif area:
        post["district"] = area
    if not roundup:
        phones = [p for p in addresses.find_phones(text) if addresses.phone_in_city(p, scope)]
        if len(phones) == 1:  # 多個電話時分不出哪一個是這家店的
            post["phone"] = phones[0]
        price = prices.extract(title, text)
        if price:
            post["price"] = price
    return post


def drop_repeated_prices(posts):
    """同一站一半以上的文章都「寫明」同一個金額時，那是頁尾推薦文章之類的重複文字，不是這家店的價格。"""
    stated = [p["price"]["amount"] for p in posts if (p.get("price") or {}).get("basis") == "stated"]
    repeated = {amount for amount in set(stated) if len(stated) >= 8 and stated.count(amount) * 2 > len(stated)}
    for post in posts:
        price = post.get("price") or {}
        if price.get("basis") == "stated" and price["amount"] in repeated:
            del post["price"]
    return posts


_PHOTO_RE = re.compile(r"//[^\"'\s<>]{1,400}?\.(?:jpe?g|png|webp|gif)", re.I)  # 從「//」開始找，長文字不會變慢
_FOLDER_RE = re.compile(r"/(20\d\d)/(0[1-9]|1[0-2])/")  # WordPress 的上傳年月
_TAKEN_RE = re.compile(r"(?<!\d)(20[012]\d)(0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?:\d{6})?(?!\d)")  # 檔名「PXL_20220710_…」「20260224174156_0_…」
_UNIX_RE = re.compile(r"(?<!\d)(1[5-9]\d{8})(?:\d{3})?(?!\d)")  # 檔名「1794414465-….jpg」是上傳的時間戳
_FLICKR_RE = re.compile(r"static\.?flickr\.com/\d+/(\d{10,12})_")
_SIZE_RE = re.compile(r"-(?:\d+x\d+|scaled)(?=\.\w+$)")
_REVISIT_RE = re.compile(  # 「2026年5月再訪」「2026再訪」「2026.06.27(六) 再訪更新」；「2026年想再訪」不算
    r"(?<!\d)(20\d\d)\s?[年./-]?\s?(?:(1[0-2]|0?[1-9])(?!\d)\s?[月./-]?\s?(?:\d{1,2}(?!\d)[日號]?)?)?(?:[（(][一二三四五六日][）)])?"
    r"\s?[^，。！？\s<>想待會歡\d]{0,5}\s?(?:再|回|重|二|三)訪")
SHARED_POSTS = 5  # 同一張圖出現在這麼多篇文章，是橫幅或簽名檔，不是這家店的照片


def _flickr_month(number):
    """Flickr 的照片編號照上傳順序給：2026 年 2 月初約 550.75 億，每個月約多 5,900 萬（以同一站的新文章校準，誤差一兩個月）。"""
    months = 2026 * 12 + 1 + (number - 55_075_000_000) // 59_000_000
    return f"{months // 12}-{months % 12 + 1:02d}"


def photo_months(body):
    """內文每張照片的年月 {網址: "2026-02"}，看不出日期的不列。"""
    photos = {}
    for url in _PHOTO_RE.findall(body or ""):
        name = url.rsplit("/", 1)[-1]
        folder, taken, unix, flickr = _FOLDER_RE.search(url), _TAKEN_RE.search(name), _UNIX_RE.search(name), _FLICKR_RE.search(url)
        # 檔名的日期優先：舊照片重新上傳不算新的；新照片補進舊文章時，WordPress 會放在舊文章的年月資料夾
        if taken or folder and not unix:
            month = "-".join((taken or folder).groups())
        elif unix:
            month = datetime.fromtimestamp(int(unix[1]), TAIPEI_TZ).strftime("%Y-%m")
        elif flickr:
            month = _flickr_month(int(flickr[1]))
        else:
            continue
        photos[_SIZE_RE.sub("", url)] = month  # 同一張照片的各種尺寸算一張
    return photos


def revisited(body):
    """內文註明的再訪年月 ["2026-05"]，只寫年份的是 ["2026"]。連到別篇文章的文字不看。"""
    text = unescape(re.sub(r"<a\b.*?</a>|<[^>]+>", "", body or "", flags=re.S | re.I))
    return [f"{year}-{int(month):02d}" if month else year for year, month in _REVISIT_RE.findall(text)]


def has_new_visit(check, since, shared=()):
    """since（年月）之後有沒有新照片或註明再訪：舊文只換一兩張圖、其他都是舊照片的不算。

    shared：好幾篇文章共用的圖，不看。發布一個月後才有的是側欄或推薦文章的縮圖，也不看。"""
    year, month = map(int, check["month"].split("-"))
    late = f"{year + month // 12}-{month % 12 + 1:02d}"
    dated = [m for url, m in check["photos"].items() if m <= late and url not in shared]
    recent = sum(m >= since for m in dated)
    return any(since <= m <= late for m in check["revisited"]) or recent >= 5 or recent * 4 >= len(dated) > 0


def shared_photos(checks):
    count = Counter(url for check in checks for url in check["photos"])
    return {url for url, n in count.items() if n >= SHARED_POSTS}


def old_post_id(blog, since, get):
    """since 以前建立的文章，編號都比這個數字小；看不出來時回 None。

    WordPress 的編號照建立順序給，改發布日期不會變。取 since 以前最後 20 篇裡第 2 大的
    （這 20 篇多半也有舊文；最大的可能是後來才補登的）；不足 4 篇的站是新開的，不判斷。"""
    found = json.loads(get(f"https://{blog['host']}/wp-json/wp/v2/posts?per_page=20&before={since}T00:00:00&_fields=id").strip())
    ids = sorted((post["id"] for post in found), reverse=True)
    return ids[1] if len(ids) > 3 else None


def parse_wordpress(payload, blog):
    items = json.loads(payload.strip())
    if not isinstance(items, list):
        raise ValueError("REST API 回應不是文章清單")
    posts = []
    for i in items:
        body, day = i.get("content", {}).get("rendered", ""), i["date"][:10]
        post = derive(i["title"]["rendered"], i["link"], day, body, blog, i.get("categories", ()))
        if i.get("id"):  # fetch_posts 用來判斷是不是改日期重新上架的舊文，用完就拿掉
            post["check"] = {"id": i["id"], "month": day[:7], "photos": photo_months(body), "revisited": revisited(body)}
        posts.append(post)
    return posts


def parse_rss(xml_text, blog):
    posts = []
    for item in ET.fromstring(xml_text.strip().encode("utf-8")).findall("channel/item"):
        day = parsedate_to_datetime(item.findtext("pubDate")).astimezone(TAIPEI_TZ)
        body, day = item.findtext(CONTENT_TAG) or item.findtext("description") or "", day.date().isoformat()
        post = derive(item.findtext("title"), (item.findtext("link") or "").strip(), day, body, blog)
        if blog.get("old_id"):  # 用 guid「?p=編號」判斷改日期的舊文；沒有編號的是搬家前的文章，更舊
            number = re.search(r"[?&]p=(\d+)", item.findtext("guid") or "")
            post["check"] = {"id": int(number[1]) if number else 0, "month": day[:7], "photos": photo_months(body), "revisited": revisited(body)}
        posts.append(post)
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


def crawl_delay(robots_text, agent=USER_AGENT):
    """兩次請求之間要等幾秒：robots.txt 要求的 Crawl-delay 比我們的間隔長時照它的。"""
    parser = urllib.robotparser.RobotFileParser()
    parser.modified()
    # 標準函式庫只認整數秒，小數往上進
    parser.parse(re.sub(r"(?im)^(\s*crawl-delay\s*:\s*)(\d+)\.\d+", lambda m: m[1] + str(int(m[2]) + 1),
                        robots_text).splitlines())
    seconds = max(DELAY_SECONDS, float(parser.crawl_delay(agent) or 0))
    if seconds > MAX_DELAY_SECONDS:
        raise ValueError(f"robots.txt 要求每次間隔 {seconds:.0f} 秒，每日更新等不了")
    return seconds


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
        # 有的主機一次產生 100 篇會記憶體不足、回傳空白，改抓小頁就正常
        if not payload.startswith("[") and (payload or size < PAGE_SIZE):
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


def fetch_posts(blog, since, get=_get, sleep=time.sleep, today=None, at_least=0):
    """抓 since（ISO 日期）之後的文章，改日期重新上架的舊文不收。robots.txt 不允許時拋 RobotsDisallowed。

    網站給的不到 at_least 篇時拋 ValueError：整年重抓會取代快取，不能被一次空白或截斷的回應清掉。"""
    try:
        robots = get(f"https://{blog['host']}/robots.txt")
    except urllib.error.HTTPError as err:
        if err.code not in (404, 410):  # 沒有 robots.txt 視為允許，其他錯誤不硬抓
            raise
        robots = ""
    feeds = _feeds(blog) if blog["type"] == "rss" else [None]
    if not all(robots_allows(robots, page_url(blog, since, 1, feed)) for feed in feeds):
        raise RobotsDisallowed(blog["host"])
    pause = crawl_delay(robots)

    def wait(_seconds):
        sleep(pause)
    posts = {}
    for feed in feeds:  # RSS 可有多個標籤（台北美食、新北市美食），同一篇只留一次
        for page in range(1, MAX_PAGES + 1):
            wait(pause)
            if blog["type"] == "rss":
                found = parse_rss(get(page_url(blog, since, page, feed)), blog)
                full = bool(found) and min(p["date"] for p in found) >= since
            else:
                try:
                    found, count = _wordpress_page(blog, since, page, get, wait)
                except urllib.error.HTTPError as err:
                    if err.code == 400 and page > 1:  # 上一頁剛好是最後一頁
                        break
                    raise
                full = count >= PAGE_SIZE
            posts.update((p["url"], p) for p in found if p["date"] >= since)
            if not full:
                break
    if len(posts) < at_least:
        raise ValueError(f"只拿到 {len(posts)} 篇，快取有 {at_least} 篇以上")
    old_day = ((today or date.today()) - timedelta(days=OLD_POST_DAYS)).isoformat()
    checks = {url: post.pop("check") for url, post in posts.items() if "check" in post}
    shared = shared_photos(checks.values())
    unproven = {url: check["id"] for url, check in checks.items() if not has_new_visit(check, old_day[:7], shared)}
    if unproven:
        oldest = blog.get("old_id")
        if not oldest:
            wait(pause)
            oldest = old_post_id(blog, old_day, get)
        for url, number in unproven.items():
            if oldest and number < oldest:
                del posts[url]
    return list(posts.values())
