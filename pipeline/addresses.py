"""涵蓋城市（見 cities.py）的地址與電話抽取、正規化比對。"""
from __future__ import annotations

import re
import unicodedata

from .cities import AREA_ALT, CITY_PREFIX, RAW_ALT, resolve

_DIGITS = {c: str(i) for i, c in enumerate("〇一二三四五六七八九")}
_NUM = r"[0-9〇一二三四五六七八九十]+"
_STREET = (
    r"(?P<road>[一-鿿]{1,6}?(?:大道|路|街))"
    rf"(?:\s*(?P<sec>[東西南北]?{_NUM})\s*段)?"  # 竹北有「光明六路東一段」
    rf"(?:\s*(?P<lane>{_NUM})\s*巷)?"
    rf"(?:\s*(?P<alley>{_NUM})\s*弄)?"
    rf"\s*(?P<no>{_NUM})(?:\s*[-之]\s*(?P<sub>{_NUM}))?\s*號"
)
_STREET_RE = re.compile(_STREET)
_ADDRESS_RE = re.compile(
    rf"(?P<city>{AREA_ALT})\s*(?P<district>{RAW_ALT})\s*(?:[一-鿿]{{1,3}}[里村]\s*)?(?:\d{{1,3}}鄰\s*)?{_STREET}")
_LABEL_RE = re.compile(r"(?:地址|店址|地點|位置|Address|Add)\s*[:：︰｜|】\]]?\s*", re.I)
_OTHER_CITY_RE = re.compile(
    r"\d{0,6}\s*(?:基隆市|苗栗縣|彰化縣|南投縣|雲林縣|嘉義[市縣]|"
    r"屏東縣|宜蘭縣|花蓮縣|[台臺]東縣|澎湖縣|金門縣|連江縣)")
# 02、04 是 8 碼，03、06、07 是 7 碼
_PHONE_RE = re.compile(r"(?<!\d)(?<!\d[-/])(?:\+?886[\s\-]*|\(?0\)?)\(?(?:([24])\)?[\s\-)]*(\d{4})[\s\-]*(\d{4})|"
                       r"([367])\)?[\s\-)]*(\d{3})[\s\-]*(\d{4}))(?!\d)")


def _number(text):
    """「三」「十二」「12」都轉成阿拉伯數字字串。"""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    if "十" in text:
        tens, _, ones = text.partition("十")
        return str(int(_DIGITS.get(tens, tens or "1")) * 10 + int(_DIGITS.get(ones, ones or "0")))
    return "".join(_DIGITS.get(c, c) for c in text)


def _key(match):
    """同一門牌的不同寫法得到同一個 key；「之 1」與樓層不計。"""
    return "|".join((match["road"].replace("臺", "台"), _number(match["sec"]), _number(match["lane"]),
                     _number(match["alley"]), _number(match["no"])))


def street_key(address):
    """由店家地址取門牌 key（OSM 地址常省略市區），抽不到回 None。"""
    text = unicodedata.normalize("NFKC", address or "").replace("臺", "台")
    text = re.sub(r"^\d{3,6}\s*", "", text)
    text = re.sub(rf"^(?:台灣(?!大道))?(?:{AREA_ALT})?\s*(?:{RAW_ALT})?\s*(?:[一-鿿]{{1,3}}[里村](?!路|街|大道))?(?:\d{{1,3}}鄰)?", "", text)
    match = _STREET_RE.search(text)
    return _key(match) if match else None


def find_addresses(text):
    """找出文中所有涵蓋城市的門牌（市名與區不相符的寫法略過）。"""
    text = unicodedata.normalize("NFKC", text or "")
    found = []
    for m in _ADDRESS_RE.finditer(text):
        city = CITY_PREFIX[m["city"]]
        district = resolve(city, m["district"])
        if not district:
            continue
        found.append({"text": re.sub(r"\s+", "", m.group(0)).replace("臺", "台", 1),
                      "district": district, "city": city,
                      "key": f"{district}|{_key(m)}", "start": m.start()})
    return found


def main_address(text, found):
    """這篇文章的店址：「地址：」後面的優先；沒有標籤時，全文只有一個門牌才採用。"""
    text = unicodedata.normalize("NFKC", text or "")
    labelled = {}
    for item in found:
        before = text[max(0, item["start"] - 24):item["start"]]
        if _LABEL_RE.search(before):
            labelled[item["key"]] = item
    if len(labelled) == 1:
        return next(iter(labelled.values()))
    unique = {item["key"]: item for item in found}
    return next(iter(unique.values())) if len(unique) == 1 else None


def labelled_outside(text):
    """「地址：」後面是不是涵蓋城市以外的縣市。"""
    text = unicodedata.normalize("NFKC", text or "")
    return any(_OTHER_CITY_RE.match(text, m.end()) for m in _LABEL_RE.finditer(text))


def find_phones(text):
    """文中的市話，不重複。02 只留後 8 碼，其餘加區碼（「4-22334455」「6-2223344」）。"""
    text = unicodedata.normalize("NFKC", text or "")
    found = []
    for area, a, b, short, c, d in _PHONE_RE.findall(text):
        found.append(a + b if area == "2" else f"{area}-{a}{b}" if area else f"{short}-{c}{d}")
    return list(dict.fromkeys(found))
