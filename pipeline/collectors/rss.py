"""中文美食部落格 RSS / Atom 解析。

只保存標題、日期、來源、連結與自寫摘要，不轉載全文（見 docs/DATA_POLICY.md）。
"""
from __future__ import annotations

import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape

USER_AGENT = "taipei-food-tool/0.1 (+https://github.com/co2water/taipei-food-tool)"
ATOM_NS = "{http://www.w3.org/2005/Atom}"


def _clean(text):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _parse_date(raw):
    if not raw:
        return None
    raw = raw.strip()
    try:
        return parsedate_to_datetime(raw).date().isoformat()
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def parse_feed(xml_text, source_name=None):
    """解析 RSS 2.0 或 Atom，回傳文章 dict 列表。"""
    if isinstance(xml_text, str):
        xml_text = xml_text.encode("utf-8")
    root = ET.fromstring(xml_text)
    items = []

    channel = root.find("channel")
    if channel is not None:  # RSS 2.0
        feed_title = _clean(channel.findtext("title"))
        for item in channel.findall("item"):
            items.append(
                {
                    "title": _clean(item.findtext("title")),
                    "url": (item.findtext("link") or "").strip(),
                    "date": _parse_date(item.findtext("pubDate")),
                    "summary": _clean(item.findtext("description"))[:300],
                    "source": source_name or feed_title or "blog",
                }
            )
        return items

    # Atom
    feed_title = _clean(root.findtext(f"{ATOM_NS}title"))
    for entry in root.findall(f"{ATOM_NS}entry"):
        link = ""
        for link_el in entry.findall(f"{ATOM_NS}link"):
            if link_el.get("rel") in (None, "alternate"):
                link = link_el.get("href", "")
                break
        items.append(
            {
                "title": _clean(entry.findtext(f"{ATOM_NS}title")),
                "url": link,
                "date": _parse_date(
                    entry.findtext(f"{ATOM_NS}published")
                    or entry.findtext(f"{ATOM_NS}updated")
                ),
                "summary": _clean(
                    entry.findtext(f"{ATOM_NS}summary")
                    or entry.findtext(f"{ATOM_NS}content")
                )[:300],
                "source": source_name or feed_title or "blog",
            }
        )
    return items


def fetch_feed(url, source_name=None, timeout=20):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return parse_feed(response.read(), source_name=source_name)


def recent_items(items, days=365, today=None):
    """只保留近 days 天的文章（無日期者保留並標記，由呼叫端決定）。"""
    today = today or datetime.now(timezone.utc).date()
    kept = []
    for item in items:
        if not item.get("date"):
            kept.append(item)
            continue
        try:
            item_date = datetime.fromisoformat(item["date"]).date()
        except ValueError:
            kept.append(item)
            continue
        if (today - item_date).days <= days:
            kept.append(item)
    return kept
