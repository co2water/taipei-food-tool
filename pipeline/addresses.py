"""涵蓋城市（見 cities.py）的地址與電話抽取、正規化比對。"""
from __future__ import annotations

import re
import unicodedata

from .cities import AREA_ALT, CITIES, CITY_PREFIX, RAW_ALT, plain_tai, resolve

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
_PLACE_RE = re.compile(rf"\d{{0,6}}\s*(?P<city>{AREA_ALT})\s*(?P<district>{RAW_ALT})")
# 縣轄市和鄉鎮的名稱全台不重複，常省略縣名：「宜蘭市中山路」「花蓮吉安鄉中央路」「羅東鎮公正路」
_TOWN_COUNTY = {raw: area for city in CITIES.values() for area, names in city["areas"].items()
                if area.endswith("縣") for raw in names}
_TOWN_RE = re.compile(rf"(?<![縣一-鿿])(?:宜蘭|花蓮|新竹|苗栗|南投|屏東|彰化|雲林|嘉義|台東|澎湖|金門|馬祖|連江)?\s*({'|'.join(_TOWN_COUNTY)})")
_LABEL_RE = re.compile(r"(?:地址|店址|地點|位置|Address|Add)\s*[:：︰｜|】\]]?\s*", re.I)
# 離島的門牌多半沒有路名，寫的是村里或聚落：「湖西鄉湖西村141-1號」「馬公市鎖港里鎖管港121-2號」「北竿鄉塘岐村273之8號」
_ISLANDS = {key: names for key in ("penghu", "kinmen", "lienchiang") for names in CITIES[key]["areas"].values()}
_SPOT_RE = re.compile(
    rf"(?P<city>澎湖縣|金門縣|連江縣)\s*(?P<district>{'|'.join(n for names in _ISLANDS.values() for n in names)})\s*"
    r"(?:(?P<village>[一-鿿]{1,4}?[里村])(?![里村])\s*)?(?:\d{1,3}鄰\s*)?(?P<spot>[一-鿿]{1,5}?)?\s*"
    r"(?P<no>\d+)(?:\s*[-之]\s*(?P<sub>\d+))?\s*號(?:\s*之\s*(?P<sub2>\d+)(?!\s*樓))?")
# 鄉下的門牌也常沒有路名：「中埔鄉社口村檨仔林17-16號」「魚池鄉通文巷6-31號」「通霄鎮白東里5鄰37號」「中埔鄉汴頭1附71號」
_RURAL_RE = re.compile(
    rf"(?:(?:{AREA_ALT})\s*(?:{RAW_ALT})|(?:{RAW_ALT}))?\s*(?:(?P<village>[一-鿿]{{1,3}}(?<!新)[里村])\s*)?(?:\d{{1,3}}鄰\s*)?(?P<spot>[一-鿿]{{2,8}}?)?\s*"
    r"(?:(?P<lane>\d+)\s*巷\s*)?(?:(?P<alley>\d+)\s*弄\s*)?(?P<no>\d+)(?:\s*[-之附]\s*(?P<sub>\d+))?\s*號")
_SPOT_ALIAS = {"福沃": "福澳", "塘歧": "塘岐"}
_ISLET_RE = re.compile(r"(?:連江縣?|馬祖)\s*(南竿|北竿|東引|莒光)(?!鄉)島?(?=\s*[一-鿿]{2}村)")  # 「連江縣北竿塘岐村」漏了鄉
# 02、04 是 8 碼，03、05、06、07、08 是 7 碼；彰化的 04 是 7、8 開頭的 7 碼。
# 08 之後 7、8 是屏東，9 是台東，2 是金門，36 是馬祖（0800 是免付費電話）
_PHONE_RE = re.compile(r"(?<!\d)(?<!\d[-/])(?:\+?886[\s\-]*|\(?0\)?)\(?(?:([24])\)?[\s\-)]*(\d{4})[\s\-]*(\d{4})|"
                       r"([3567]|4(?=\)?[\s\-)]*[78])|8(?=\)?[\s\-)]*(?:[2789]|36)))\)?[\s\-)]*(\d{3})[\s\-]*(\d{4}))(?!\d)")


def fix_spots(text):
    """離島地名的異寫統一。"""
    for old, new in _SPOT_ALIAS.items():
        text = text.replace(old, new)
    return text


def _spot_key(match):
    """沒有路名的門牌：聚落名當成路名（「湖西村141號」「湖西村湖西141號」都是「湖西||||141」）。"""
    place = re.sub("^[東西]莒", "", match["spot"] or (match["village"] or "")[:-1])  # 莒光鄉的兩個島
    return f"{fix_spots(place)}||||{int(match['no'])}" if place else None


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


def door_key(address):
    """和 street_key 一樣，但「之 1」也算進去（「18之1號」是「…|18-1」）：鄉下的之幾號可以差好幾百公尺。"""
    spot = _spot(address)
    if spot:
        return _spot_key(spot) + (f"-{int(spot['sub'] or spot['sub2'])}" if spot["sub"] or spot["sub2"] else "")
    address = re.sub(rf"號\s*之\s*({_NUM})(?!\s*樓)", r"之\1號", unicodedata.normalize("NFKC", address or ""))  # 「12號之1」就是「12之1號」
    match = _street(address)
    return _key(match) + (f"-{_number(match['sub'])}" if match["sub"] else "") if match else _rural_key(address)


def _rural_key(address):
    """沒有路名的門牌，聚落（沒寫就用村里）或「某某巷」當成路名；認不出來回 None。"""
    match = _RURAL_RE.match(re.sub(r"^\d{3,6}\s*", "", _clean(address)))
    place = match and re.sub("(?<!新)[里村]$", "", match["spot"] or match["village"] or "")  # 聚落也有叫「豐村」的，寫法不同要得到同一個 key
    if not place or place.endswith("臨"):  # 「某路臨12號」是臨時門牌
        return None
    number = str(int(match["no"])) + (f"-{int(match['sub'])}" if match["sub"] else "")
    return "|".join((place, "", match["lane"] or "", match["alley"] or "", number))


def street_key(address):
    """由店家地址取門牌 key（OSM 地址常省略市區），抽不到回 None。"""
    spot = _spot(address)
    if spot:
        return _spot_key(spot)
    match = _street(address)
    return _key(match) if match else None


def _spot(address):
    """離島沒有路名的門牌；有路名或看不出聚落時回 None。"""
    text = _clean(address or "")
    match = _SPOT_RE.search(text)
    return match if match and _spot_key(match) and not _ADDRESS_RE.search(text) else None


def _street(address):
    text = unicodedata.normalize("NFKC", address or "").replace("臺", "台")
    text = re.sub(r"^\d{3,6}\s*", "", text)
    text = re.sub(rf"^(?:台灣(?!大道))?(?:{AREA_ALT})?\s*(?:{RAW_ALT})?\s*(?:[一-鿿]{{1,3}}[里村](?!路|街|大道))?(?:\d{{1,3}}鄰)?", "", text)
    return _STREET_RE.search(text)


def _clean(text):
    """全形轉半形，並補上鄉鎮前省略的縣名。"""
    text = _ISLET_RE.sub(r"連江縣\1鄉", unicodedata.normalize("NFKC", plain_tai(text)))
    return _TOWN_RE.sub(lambda m: _TOWN_COUNTY[m.group(1)] + m.group(1), text)


def find_addresses(text):
    """找出文中所有涵蓋城市的門牌（市名與區不相符的寫法略過）。"""
    text = _clean(text)
    found = []
    matches = [(m, _key(m)) for m in _ADDRESS_RE.finditer(text)]
    starts = {m.start() for m, _ in matches}
    matches += [(m, _spot_key(m)) for m in _SPOT_RE.finditer(text) if m.start() not in starts]
    for m, key in sorted(matches, key=lambda item: item[0].start()):
        city = CITY_PREFIX[m["city"]]
        district = resolve(city, m["district"])
        if not district or not key:
            continue
        found.append({"text": re.sub(r"\s+", "", m.group(0)).replace("臺", "台", 1),
                      "district": district, "city": city,
                      "key": f"{district}|{key}", "start": m.start()})
    return found


def labelled(text, found):
    """寫在「地址：」後面的門牌，不重複。"""
    text = _clean(text)
    return list({item["key"]: item for item in found
                 if _LABEL_RE.search(text[max(0, item["start"] - 24):item["start"]])}.values())


def main_address(text, found, city=None, district=None):
    """這篇文章的店址：「地址：」後面的優先；沒有標籤時，全文只有一個門牌才採用。

    有好幾個門牌時（列了別的分店），只剩一個和標題寫的市、區相符就用它。"""
    unique = {item["key"]: item for item in found}
    for items in (labelled(text, found), list(unique.values())):
        if len(items) == 1:
            return items[0]
    for place, field in ((city, "city"), (district, "district")):
        same = [item for item in unique.values() if place and item[field] == place]
        if len(same) == 1:
            return same[0]
    return None


def labelled_place(text):
    """「地址：」後面寫的行政區，給沒有路名的門牌用（「員山鄉湖北村12鄰99號」）；寫了兩個不同的回 None。"""
    text = _clean(text)
    places = [_PLACE_RE.match(text, m.end()) for m in _LABEL_RE.finditer(text)]
    districts = {resolve(CITY_PREFIX[m["city"]], m["district"]) for m in places if m} - {None}
    return districts.pop() if len(districts) == 1 else None


def place_in(address):
    """店家地址寫明的行政區（要有市名，或全台不重複的鄉鎮名）；沒寫回 None。"""
    match = _PLACE_RE.match(re.sub(r"^(?:台灣|臺灣)", "", _clean(address).strip()))
    return resolve(CITY_PREFIX[match["city"]], match["district"]) if match else None


def find_phones(text):
    """文中的市話，不重複。02 只留後 8 碼，其餘加區碼（「4-22334455」「6-2223344」）。"""
    text = unicodedata.normalize("NFKC", text or "")
    # 台東是 089 加 6 碼，南投是 049 加 7 碼，苗栗是 037 加 6 碼；宜蘭、花蓮也常寫成舊區碼：「(039)361-234」「038-333-555」「+886 38 359 819」
    text = re.sub(r"(?<!\d)(?:\+?886[\s\-]*|\(?0)3([789])\)?[\s\-]*(\d{2})[\s\-]?(\d)[\s\-]?(\d{3})(?!\d)",
                  r"03-\1\2\3\4", text)
    text = re.sub(r"(?<!\d)(?:\+?886[\s\-]*|\(?0)49\)?[\s\-]*(\d(?:[\s\-]?\d){6})(?!\d)",
                  lambda m: "04-9" + re.sub(r"\D", "", m[1]), text)
    text = re.sub(r"(?<!\d)(?:\+?886[\s\-]*|\(?0)89\)?[\s\-]*(\d(?:[\s\-]?\d){5})(?!\d)",
                  lambda m: "08-9" + re.sub(r"\D", "", m[1]), text)
    # 金門是 082 加 6 碼，馬祖是 0836 加 5 碼
    text = re.sub(r"(?<!\d)(?:\+?886[\s\-]*|\(?0)82\)?[\s\-]*(\d(?:[\s\-]?\d){5})(?!\d)",
                  lambda m: "08-2" + re.sub(r"\D", "", m[1]), text)
    text = re.sub(r"(?<!\d)(?:\+?886[\s\-]*|\(?0)836\)?[\s\-]*(\d(?:[\s\-]?\d){4})(?!\d)",
                  lambda m: "08-36" + re.sub(r"\D", "", m[1]), text)
    found = []
    for area, a, b, short, c, d in _PHONE_RE.findall(text):
        found.append(a + b if area == "2" else f"{area}-{a}{b}" if area else f"{short}-{c}{d}")
    return list(dict.fromkeys(found))


# 各地市話開頭（find_phones 的寫法）；卓蘭屬苗栗但用 04，芬園屬彰化但用 049
_PHONE_AREAS = {"taipei": "", "new_taipei": "", "keelung": "", "taoyuan": ("3-",), "hsinchu": ("3-",),
                "miaoli": ("3-", "4-"), "taichung": ("4-2", "4-3"), "nantou": ("4-9",), "tainan": ("6-",),
                "kaohsiung": ("7-",), "pingtung": ("8-7", "8-8"), "yilan": ("3-9",), "hualien": ("3-8",),
                "changhua": ("4-7", "4-8", "4-9"), "yunlin": ("5-",), "chiayi": ("5-",), "taitung": ("8-9",),
                "penghu": ("6-9",), "kinmen": ("8-2",), "lienchiang": ("8-36",)}


def phone_in_city(phone, city):
    """電話區碼和城市對不對得上；不知道城市時不判斷。"""
    if city not in _PHONE_AREAS:
        return True
    if not _PHONE_AREAS[city]:
        return "-" not in phone  # 02
    return phone.startswith(_PHONE_AREAS[city])
