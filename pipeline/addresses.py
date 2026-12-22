"""台北市、新北市地址與電話的抽取、正規化比對。"""
from __future__ import annotations

import re
import unicodedata

from .cities import ALL_DISTRICTS, CITY_NAMES, city_of

DISTRICTS = ALL_DISTRICTS
_DIGITS = {c: str(i) for i, c in enumerate("〇一二三四五六七八九")}
_NUM = r"[0-9〇一二三四五六七八九十]+"
_STREET = (
    r"(?P<road>[一-鿿]{1,6}?(?:大道|路|街))"
    rf"(?:\s*(?P<sec>{_NUM})\s*段)?"
    rf"(?:\s*(?P<lane>{_NUM})\s*巷)?"
    rf"(?:\s*(?P<alley>{_NUM})\s*弄)?"
    rf"\s*(?P<no>{_NUM})(?:\s*[-之]\s*(?P<sub>{_NUM}))?\s*號"
)
_STREET_RE = re.compile(_STREET)
_ADDRESS_RE = re.compile(
    r"(?P<city>[台臺]北市|新北市)\s*(?P<district>%s)\s*(?:[一-鿿]{1,3}里\s*)?%s" % ("|".join(DISTRICTS), _STREET))
_LABEL_RE = re.compile(r"(?:地址|店址|地點|位置|Address|Add)\s*[:：︰｜|】\]]?\s*", re.I)
_OTHER_CITY_RE = re.compile(
    r"\d{0,6}\s*(?:基隆市|桃園市|新竹[市縣]|苗栗縣|[台臺]中市|彰化縣|南投縣|雲林縣|嘉義[市縣]|"
    r"[台臺]南市|高雄市|屏東縣|宜蘭縣|花蓮縣|[台臺]東縣|澎湖縣|金門縣|連江縣)")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?886[\s\-]*|\(?0\)?)\(?2\)?[\s\-)]*(\d{4})[\s\-]*(\d{4})(?!\d)")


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
    text = re.sub(r"^(?:台灣)?(?:台北市|新北市)?\s*(?:%s)?\s*(?:[一-鿿]{1,3}里)?" % "|".join(DISTRICTS), "", text)
    match = _STREET_RE.search(text)
    return _key(match) if match else None


def find_addresses(text):
    """找出文中所有台北市、新北市門牌（市名與區不相符的寫法略過）。"""
    text = unicodedata.normalize("NFKC", text or "")
    found = []
    for m in _ADDRESS_RE.finditer(text):
        city = city_of(m["district"])
        if CITY_NAMES[city] != m["city"].replace("臺", "台"):
            continue
        found.append({"text": re.sub(r"\s+", "", m.group(0)).replace("臺北市", "台北市"),
                      "district": m["district"], "city": city,
                      "key": f"{m['district']}|{_key(m)}", "start": m.start()})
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
    """「地址：」後面是不是台北市、新北市以外的縣市。"""
    text = unicodedata.normalize("NFKC", text or "")
    return any(_OTHER_CITY_RE.match(text, m.end()) for m in _LABEL_RE.finditer(text))


def find_phones(text):
    """文中的 02 市話（台北、新北都是 8 碼，不重複）。"""
    text = unicodedata.normalize("NFKC", text or "")
    return list(dict.fromkeys(a + b for a, b in _PHONE_RE.findall(text)))
