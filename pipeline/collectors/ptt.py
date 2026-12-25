"""PTT 美食版（Food）收集器。

合規原則（見 docs/DATA_POLICY.md）：
- 禮貌抓取：固定 User-Agent、請求間隔限速、每日增量。
- 只保存標題／日期／作者 ID／推噓數／連結，不轉載全文與推文原文。
- 只收食記類文章，請益文僅作熱門詢問訊號、不算評論。
"""
from __future__ import annotations

import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape

BASE_URL = "https://www.ptt.cc"
BOARD = "Food"
USER_AGENT = "taipei-food-tool/0.1 (+https://github.com/co2water/taipei-food-tool)"
DEFAULT_DELAY_SECONDS = 2.0  # 禮貌限速：每請求至少間隔秒數

REVIEW_CATEGORIES = ("食記", "心得", "推薦")
QUESTION_CATEGORIES = ("請益", "問題", "詢問")


def parse_push_count(raw):
    """解析看板列表的推文數欄位：''->0、'爆'->100（下限）、'X1'..'X9' 為負評。"""
    if raw is None:
        return 0
    text = str(raw).strip()
    if not text:
        return 0
    if text == "爆":
        return 100
    match = re.fullmatch(r"X(\d)", text)
    if match:
        return -10 * int(match.group(1))
    try:
        return int(text)
    except ValueError:
        return 0


def date_from_url(url):
    """由文章網址的 epoch 取完整日期（列表頁只有「月/日」，沒有年份）。"""
    match = re.search(r"/[MG]\.(\d{9,10})\.", url or "")
    if not match:
        return None
    taipei = timezone(timedelta(hours=8))
    return datetime.fromtimestamp(int(match.group(1)), taipei).date().isoformat()


def title_category(title):
    """從標題開頭的 [分類] 取出分類，沒有則回傳 None。"""
    match = re.match(r"\s*(?:Fw:\s*)?\[([^\]]+)\]", title or "")
    return match.group(1).strip() if match else None


def is_food_review(title):
    """是否為食記類文章（要收進評論的）。"""
    category = title_category(title)
    if category is None:
        return False
    return any(key in category for key in REVIEW_CATEGORIES)


def is_question(title):
    category = title_category(title)
    if category is None:
        return False
    return any(key in category for key in QUESTION_CATEGORIES)


def _strip_tags(fragment):
    return unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def parse_board_index(html):
    """解析 PTT 看板列表頁，回傳文章 dict 列表（不含置底公告的判斷由呼叫端決定）。"""
    posts = []
    # 每篇文章是一個 <div class="r-ent"> ... </div> 區塊
    blocks = re.split(r'<div class="r-ent">', html)[1:]
    for block in blocks:
        title_match = re.search(
            r'<div class="title">\s*(?:<a href="([^"]+)">)?(.*?)(?:</a>)?\s*</div>',
            block,
            re.S,
        )
        if not title_match:
            continue
        href = title_match.group(1)
        title = _strip_tags(title_match.group(2))
        if not title or href is None:
            continue  # 已刪文沒有連結
        nrec_match = re.search(r'<div class="nrec">(?:<span[^>]*>)?([^<]*)(?:</span>)?</div>', block)
        author_match = re.search(r'<div class="author">([^<]*)</div>', block)
        date_match = re.search(r'<div class="date">([^<]*)</div>', block)
        posts.append(
            {
                "title": title,
                "category": title_category(title),
                "url": BASE_URL + href if href.startswith("/") else href,
                "author": _strip_tags(author_match.group(1)) if author_match else None,
                "date": _strip_tags(date_match.group(1)) if date_match else None,
                "push_count": parse_push_count(nrec_match.group(1) if nrec_match else ""),
                "is_review": is_food_review(title),
                "is_question": is_question(title),
                "source": "ptt",
            }
        )
    return posts


def parse_article(html):
    """解析 PTT 文章頁：只取 meta 與推/噓/→ 計數，不保存內文與推文原文。"""
    def meta(label):
        match = re.search(
            r'<span class="article-meta-tag">%s</span>\s*<span class="article-meta-value">([^<]*)</span>'
            % re.escape(label),
            html,
        )
        return _strip_tags(match.group(1)) if match else None

    tags = re.findall(r'<span class="[^"]*push-tag[^"]*">\s*(推|噓|→)\s*</span>', html)
    return {
        "author": meta("作者"),
        "title": meta("標題"),
        "date": meta("時間"),
        "push": tags.count("推"),
        "boo": tags.count("噓"),
        "neutral": tags.count("→"),
        "source": "ptt",
    }


def _fetch_index(url, delay=DEFAULT_DELAY_SECONDS, timeout=20):
    if delay:
        time.sleep(delay)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Cookie": "over18=1"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        html = response.read().decode("utf-8", errors="replace")
    return parse_board_index(html)


def fetch_board_page(board=BOARD, page=None, delay=DEFAULT_DELAY_SECONDS, timeout=20):
    """抓取看板列表一頁（page=None 為最新頁）。呼叫端應控制總量。"""
    suffix = "index.html" if page is None else f"index{page}.html"
    return _fetch_index(f"{BASE_URL}/bbs/{board}/{suffix}", delay=delay, timeout=timeout)


def board_search_url(query, board=BOARD, page=1):
    """看板內搜尋網址。Food 版最新頁多為非台北食記，台北工具應搜尋「台北」。"""
    url = f"{BASE_URL}/bbs/{board}/search?q={urllib.parse.quote(query)}"
    return url if page <= 1 else f"{url}&page={page}"


def fetch_board_search(query="台北", board=BOARD, delay=DEFAULT_DELAY_SECONDS, timeout=20,
                       page=1):
    """抓取看板搜尋結果一頁（與列表頁同格式，parse_board_index 可直接解析）。"""
    posts = _fetch_index(board_search_url(query, board=board, page=page),
                         delay=delay, timeout=timeout)
    for post in posts:
        post["date"] = date_from_url(post["url"])
    return posts
