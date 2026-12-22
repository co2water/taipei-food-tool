"""店名抽取：從 PTT / RSS 文章標題與內文抽取餐廳名稱候選。

原則：規則式、可解釋（每個候選帶 rule 名稱與信心分數）、抽不到就回空清單
進人工審核佇列，不猜。停用詞（地區名、單獨菜系詞、行銷詞）不算店名。
"""
from __future__ import annotations

import re

from . import matching
from .cities import AMBIGUOUS_SHORT, ALL_DISTRICTS, CITIES, SAFE_SHORT, SHORT, city_of

TAIPEI_DISTRICTS = CITIES["taipei"]["districts"]
DISTRICTS = ALL_DISTRICTS  # 台北市 12 區 + 新北市 29 區
OTHER_AREAS = (
    "新北投", "台北", "臺北", "台北市", "臺北市", "新北", "新北市", "板橋", "中和", "永和",
    "新莊", "三重", "蘆洲", "淡水", "汐止", "基隆", "桃園", "中壢", "新竹",
    "台中", "臺中", "台南", "臺南", "高雄", "宜蘭", "東區", "西區", "南區", "北區",
) + tuple(s for s, d in SHORT.items() if city_of(d) == "new_taipei" and s not in AMBIGUOUS_SHORT
          and s not in ("板橋", "中和", "永和", "新莊", "三重", "蘆洲", "淡水", "汐止"))
CUISINE_WORDS = (
    "火鍋", "麻辣鍋", "涮涮鍋", "拉麵", "燒肉", "燒烤", "咖啡", "甜點", "壽司",
    "牛肉麵", "小吃", "早餐", "早午餐", "下午茶", "吃到飽", "自助餐", "居酒屋",
    "餐酒館", "牛排", "披薩", "漢堡", "義大利麵", "咖哩", "丼飯", "定食",
    "手搖飲", "飲料", "冰品", "豆花", "麵包", "烘焙", "素食", "海鮮", "熱炒",
    "港式飲茶", "飲茶", "韓式料理", "日式料理", "泰式料理", "中式料理",
    "西式料理", "餐廳", "食堂", "小館", "料理", "美食",
)
MARKETING_WORDS = (
    "台北美食", "臺北美食", "必吃", "必訪", "推薦", "食記", "心得", "開箱",
    "超好吃", "好吃", "人氣", "排隊", "名店", "新開幕", "新店", "懶人包",
    "總整理", "精選", "排行榜", "top", "cp值", "高cp", "平價", "奢華",
    "約會", "聚餐", "慶生", "打卡", "網美", "隱藏版", "在地人", "老饕",
)
DISTRICT_SHORT = SHORT  # 南港 -> 南港區、板橋 -> 板橋區
# 標題開頭的市名 -> 城市代碼；「新北投」是台北市北投區的地名，不是新北市
CITY_PREFIX = {"台北市": "taipei", "臺北市": "taipei", "台北": "taipei", "臺北": "taipei",
               "新北市": "new_taipei", "新北": "new_taipei"}
# 「台北橋」在三重與大同區之間（捷運台北橋站在三重），不當成台北市
_CITY_ALT = r"(?:台北市|臺北市|新北市|台北(?!橋)|臺北(?!橋)|新北(?!投))"
# 台北市、新北市以外的台灣縣市與常見國外地點（PTT Food 版的食記多半在這些地方，
# 標題開頭是這些地點時判定為範圍外，不進餐廳對應與審核佇列）
OTHER_CITIES = (
    "基隆", "桃園", "中壢", "新竹", "苗栗", "台中", "臺中", "彰化",
    "南投", "雲林", "嘉義", "台南", "臺南", "高雄", "屏東", "宜蘭", "花蓮",
    "台東", "臺東", "澎湖", "金門", "馬祖",
)
FOREIGN_PLACES = (
    "札幌", "東京", "大阪", "京都", "福岡", "沖繩", "福島", "名古屋", "神戶",
    "曼谷", "清邁", "首爾", "釜山", "香港", "澳門", "深圳", "上海", "北京",
    "廣州", "廈門", "新加坡", "吉隆坡", "河內", "胡志明", "峇里島", "澳洲",
    "雪梨", "墨爾本", "達拉斯", "紐約", "洛杉磯", "舊金山", "西雅圖",
    "倫敦", "巴黎", "機場貴賓室", "貴賓室",
)
_LOCATION_SEPARATOR = r"[\s\-–—。\.、:：/／|｜~～]+"
_STOP_EXACT = {
    matching.normalize_name(w)
    for w in DISTRICTS + tuple(DISTRICT_SHORT) + OTHER_AREAS
    + CUISINE_WORDS + MARKETING_WORDS
}
_TRAILING_DESCRIPTORS = (
    "食記", "心得", "推薦", "開箱", "必吃", "必訪", "初訪", "再訪", "二訪",
    "三訪", "用餐心得", "用餐體驗", "完整菜單", "菜單", "價位", "價格",
    "訂位", "排隊攻略", "排隊", "攻略", "介紹", "分享", "紀錄", "記錄",
    "沙拉吧吃到飽", "吃到飽",
)
_SENTENCE_MARKERS = ("的", "了", "是", "在", "有", "和", "與", "也", "都", "很", "超",
                     "這家", "一家", "週末", "去吃", "吃了")
_SEPARATORS = re.compile(r"[|｜\-–—~～:：/／、,，;；]")
_QUOTED_RE = re.compile(r"[「『《“]([^」』》”]{2,20})[」』》”]")
_LABELED_RE = re.compile(r"(?:店名|餐廳名稱|餐廳|店家)\s*[:：]\s*([^\n,，。;；|｜]{2,24})")
_ADDRESS_RE = re.compile(
    r"(?:地址|店址)\s*[:：]?\s*((?:台北市|臺北市|新北市)?[\u4e00-\u9fff]{2}區[^\n,，。;；]{2,30})"
)
_ADDRESS_NEIGHBOR_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9]{2,14}?)(?:位於|位在|座落在|就在)\s*"
    r"((?:台北市|臺北市|新北市)?[\u4e00-\u9fff]{2}區[^\s,，。;；]{2,24})"
)
_BRANCH_TAIL_RE = re.compile(
    r"^(?P<name>.{2,}?)[\s（(](?P<branch>[\u4e00-\u9fffA-Za-z0-9]{1,8}店)[）)]?$"
)


def _strip_bracket_prefix(title):
    """剝除標題開頭的 [食記]、【台北美食】等括號前綴，回傳 (剩餘, 括號內容清單)。"""
    brackets = []
    text = (title or "").strip()
    while True:
        match = re.match(r"^\s*[\[【（(]([^\]】）)]{1,16})[\]】）)]\s*", text)
        if not match:
            break
        brackets.append(match.group(1).strip())
        text = text[match.end():].strip()
    return text, brackets


def _district_in(text):
    text = text or ""
    for district in DISTRICTS:
        if district in text:
            return district
    # 短稱（南港/板橋）只在整段或括號內容時採用，避免店名含地名誤判
    stripped = text.strip(" 【】[]()（）")
    return DISTRICT_SHORT.get(stripped)


def _clean_candidate(raw):
    """清理候選字串：剝地區前綴、行銷/描述尾詞、分店後綴。回傳 (name, branch)。"""
    text = (raw or "").strip(" \t\r\n-–—|｜:：/／、,，。;；!！?？~～")
    text = re.sub(r"^[【\[(（][^\]】)）]*[\]】)）]\s*", "", text)
    for area in sorted(OTHER_AREAS + DISTRICTS, key=len, reverse=True):
        if text.startswith(area):
            rest = text[len(area):].lstrip(" -–—|｜:：/／、,，的")
            if len(rest) >= 2:
                text = rest
            break
    changed = True
    while changed:
        changed = False
        for word in MARKETING_WORDS:
            if text.lower().startswith(word) and len(text) > len(word) + 1:
                text = text[len(word):].lstrip(" -–—|｜:：/／、,，的！!")
                changed = True
    changed = True
    while changed:
        changed = False
        for word in _TRAILING_DESCRIPTORS:
            if text.endswith(word) and len(text) > len(word) + 1:
                text = text[: -len(word)].rstrip(" -–—|｜:：/／、,，")
                changed = True
    text = text.strip(" \t\r\n-–—|｜:：/／、,，。;；!！?？~～「」『』《》“”\"'")
    # 「範例咖啡（松山店）甜點」：分店括號後的描述詞剝除
    text = re.sub(r"^(.+[（(][^）)]*店[）)])(?:甜點|美食|食記|推薦|心得|必吃|必訪).*$",
                  r"\1", text)
    text = re.sub(r"(?:[Nn]訪|\d+訪)$", "", text).strip()
    branch = None
    match = _BRANCH_TAIL_RE.match(text)
    if match and len(match.group("name")) >= 2:
        if any(sep in text for sep in (" ", "（", "(")):
            text, branch = match.group("name").strip(), match.group("branch")
    if branch is None:
        # 無空格分店尾綴只認已知地標／行政區，避免把店名本身的「X店」切掉
        known = ("大巨蛋店", "台北漢來店", "漢來店", "總店", "本店", "旗艦店") + tuple(
            f"{short}店" for short in SAFE_SHORT
        )
        for suffix in sorted(known, key=len, reverse=True):
            if text.endswith(suffix) and len(text) > len(suffix) + 1:
                text, branch = text[: -len(suffix)].strip(), suffix
                break
    return text, branch


def _is_plausible_name(name):
    if not name or not (2 <= len(name) <= 20):
        return False
    normalized = matching.normalize_name(name)
    if not normalized or normalized in _STOP_EXACT:
        return False
    remainder = normalized
    for word in sorted(_STOP_EXACT, key=len, reverse=True):
        remainder = remainder.replace(word, "")
    if len(remainder) < 2:
        return False
    marker_hits = sum(name.count(m) for m in _SENTENCE_MARKERS)
    if marker_hits >= 2:
        return False
    if re.search(r"\d{4}年|\d+月\d+日|https?://", name):
        return False
    return True


def _add(candidates, raw, confidence, rule, district=None):
    name, branch = _clean_candidate(raw)
    if not _is_plausible_name(name):
        return
    key = matching.normalize_name(name)
    existing = candidates.get(key)
    entry = {
        "name": name,
        "branch": branch,
        "district": district,
        "confidence": confidence,
        "rule": rule,
    }
    if existing is None or confidence > existing["confidence"]:
        if existing and existing.get("branch") and not branch:
            entry["branch"] = existing["branch"]
        if existing and existing.get("district") and not district:
            entry["district"] = existing["district"]
        candidates[key] = entry
    else:
        if branch and not existing.get("branch"):
            existing["branch"] = branch
        if district and not existing.get("district"):
            existing["district"] = district


def _location_prefix(rest):
    """解析標題開頭的地點前綴（PTT 實測格式）。

    回傳 (剩餘標題, district, scope)，scope 為 "taipei" / "new_taipei" / "outside" / None。
    例：「台北大安 濟南鮮湯包…」「台北大安—印渡風情」「新北市板橋區。關仔嶺桶仔雞」
    「桃園市中壢區。Pairrrrrr Cafe」「高雄.鼓山 - 丹丹漢堡」「札幌 根室花丸…」
    """
    text = (rest or "").strip()
    district_alt = "|".join(sorted(DISTRICT_SHORT, key=len, reverse=True))
    match = re.match(rf"^(?:{_CITY_ALT}\s*)?新北投(?:{_LOCATION_SEPARATOR}|(?=[\u4e00-\u9fffA-Za-z]))(.+)$", text)
    if match:  # 北投區的新北投
        return match.group(1).strip(), "北投區", "taipei"
    # 市名 + 行政區（大安 / 大安區 / 新北板橋），可有可無分隔符
    match = re.match(
        rf"^({_CITY_ALT})\s*({district_alt})(區)?"
        rf"({_LOCATION_SEPARATOR}|(?=[\u4e00-\u9fffA-Za-z]))(.+)$",
        text,
    )
    if match:
        district = DISTRICT_SHORT[match.group(2)]
        prefix_city = CITY_PREFIX[match.group(1)]
        # 「台北板橋 某店」是口語寫法，以區為準；但「台北 永和豆漿」「台北新店（新開的店）」
        # 「新北中山路」都不是那個區：跨市時要寫「區」，或區名後面有分隔符且不是容易誤會的短稱
        if city_of(district) == prefix_city or prefix_city == "taipei" and (
                match.group(3) or match.group(4) and match.group(2) not in AMBIGUOUS_SHORT):
            return match.group(5).strip(), district, city_of(district)
    # 市名 + 菜系。…-店名（如「台北燒肉。信義新光三越A4-樂軒松阪亭」）
    match = re.match(rf"^({_CITY_ALT})(?:{_LOCATION_SEPARATOR})(.+)$", text)
    if match:
        return match.group(2).strip(), None, CITY_PREFIX[match.group(1)]
    match = re.match(rf"^({_CITY_ALT})(?=[\u4e00-\u9fffA-Za-z])(.+)$", text)
    if match and not any(match.group(2).startswith(w) for w in CUISINE_WORDS):
        return match.group(2).strip(), None, CITY_PREFIX[match.group(1)]
    # 行政區開頭（大安區 / 大安 + 分隔符）；容易誤會的短稱（新店、金山）要寫「區」
    match = re.match(
        rf"^({district_alt})(區)?{_LOCATION_SEPARATOR}(.+)$", text
    )
    if match and (match.group(2) or match.group(1) not in AMBIGUOUS_SHORT):
        district = DISTRICT_SHORT[match.group(1)]
        return match.group(3).strip(), district, city_of(district)
    # 其他縣市：X市Y區。店名 / 高雄.鼓山 - 店名 / 新竹 店名
    match = re.match(rf"^[\u4e00-\u9fff]{{2}}市[\u4e00-\u9fff]{{1,4}}區{_LOCATION_SEPARATOR}(.+)$", text)
    if match:
        return match.group(1).strip(), None, "outside"
    for place in sorted(OTHER_CITIES + FOREIGN_PLACES, key=len, reverse=True):
        if text.startswith(place):
            remainder = text[len(place):]
            stripped = re.sub(rf"^{_LOCATION_SEPARATOR}", "", remainder)
            # 「高雄.鼓山 - 丹丹漢堡」：地點段後還有分隔符，取最後一段；
            # 但「曼谷 鐵道旁咖啡店-JACK…」第一段是店名，不可切掉
            if stripped != remainder and re.search(r"[\-–—]", stripped):
                head = re.split(r"[\-–—]", stripped)[0].strip()
                if len(head) <= 4 and not head.endswith(("店", "館", "廳", "場")):
                    stripped = re.split(r"[\-–—]", stripped)[-1].strip()
            if stripped and stripped != text:
                return stripped, None, "outside"
    return text, None, None


_CITY_SIGNALS = (
    (re.compile(r"台北市|臺北市"), "taipei"),
    (re.compile(r"新北市"), "new_taipei"),
    (re.compile("|".join(DISTRICTS)), None),  # 依區判定城市
    (re.compile(r"(?:台北|臺北)(?!橋)\s*(?:%s)" % "|".join(
        s for s, d in SAFE_SHORT.items() if city_of(d) == "taipei")), "taipei"),
    (_GENERIC_TAIPEI := re.compile(r"(?:台北|臺北)(?:美食|餐廳)"), "taipei"),
    (re.compile(r"新北(?!投)\s*(?:美食|餐廳|%s)" % "|".join(
        s for s, d in SHORT.items() if city_of(d) == "new_taipei")), "new_taipei"),
)
# 部落格常把新北的店也標「台北美食」：標題另有新北的區名時不判定（樹林、三峽常是一般詞，不算）
_NEW_TAIPEI_HINT = re.compile("|".join(
    s for s, d in SAFE_SHORT.items() if city_of(d) == "new_taipei" and s not in ("樹林", "三峽")))


def classify_scope(title="", body=""):
    """判定文章屬於哪個城市："taipei" / "new_taipei" / "outside" / "unknown"。

    標題開頭地點前綴優先（「[新竹] …～台北30年老店」是新竹，不是台北）；
    無前綴時看市名／行政區／地址訊號，取最早出現的；都沒有回 unknown（不亂猜，
    仍進對應／審核佇列）。航空、機場貴賓室類直接 outside。
    """
    rest, brackets = _strip_bracket_prefix(title)
    for bracket in brackets:
        if bracket in OTHER_CITIES or bracket in FOREIGN_PLACES:
            return "outside"
        district = _district_in(bracket)
        if district:
            return city_of(district)
        match = re.match(_CITY_ALT, bracket)
        if match and not bracket.startswith("新北投"):
            if not (CITY_PREFIX[match.group(0)] == "taipei" and _GENERIC_TAIPEI.match(bracket)
                    and _NEW_TAIPEI_HINT.search(title)):
                return CITY_PREFIX[match.group(0)]
    if re.search(r"航空|貴賓室|機場", rest):
        return "outside"
    _, _, scope = _location_prefix(rest)
    if scope:
        return scope
    match = re.match(_CITY_ALT, rest)
    if match:  # 「台北燒肉。某店」
        return CITY_PREFIX[match.group(0)]
    text = f"{title} {body}"
    found = []
    for pattern, city in _CITY_SIGNALS:
        match = pattern.search(text)
        if match:
            found.append((match.start(), city or city_of(match.group(0)), pattern is _GENERIC_TAIPEI))
    if not found:
        return "unknown"
    first = min(found)
    if first[2] and _NEW_TAIPEI_HINT.search(title):
        return "unknown"
    return first[1]


def _name_from_segment(segment):
    """從標題段取店名：空格分詞時第一詞（中文）或連續外文詞為店名。

    PTT 實測：「濟南鮮湯包 總店 好吃合菜…」-> 濟南鮮湯包（總店為分店）；
    「香港鑫華茶餐廳 後悔太晚來」-> 香港鑫華茶餐廳；
    「Hërs biströ 松菸旁…」-> Hërs biströ；「Restaurant 12」整段保留。
    """
    text = (segment or "").strip()
    tokens = text.split()
    if len(tokens) <= 1:
        return text
    first = tokens[0]
    if re.fullmatch(r"[A-Za-zÀ-ÿ0-9&'’.\-]+", first):
        taken = []
        for token in tokens:
            if re.fullmatch(r"[A-Za-zÀ-ÿ0-9&'’.\-]+", token):
                taken.append(token)
            else:
                break
        return " ".join(taken) if taken else text
    if len(first) <= 12:
        # 「民生店」「總店」是分店；「好吃燒臘便當店」是描述
        if (re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]{1,8}店", tokens[1])
                and (tokens[1] in matching._BRANCH_SUFFIXES
                     or matching.split_branch("店名" + tokens[1])[1])):
            return f"{first} {tokens[1]}"
        return first
    return text


def _is_location_segment(segment):
    """標題段是否只是地點／商場／車站（不是店名），如「中山國中站」「信義新光三越A4」。"""
    text = (segment or "").strip()
    if matching.normalize_name(text) in _STOP_EXACT:
        return True
    if re.search(r"(?:站|機場|百貨|購物中心|新光三越|商圈)$", text):
        return True
    if re.search(r"新光三越|百貨公司|購物中心", text):
        return True
    _, _, scope = _location_prefix(text)
    return scope is not None and _name_from_segment(text) == text and len(text) <= 6


def extract_candidates(title="", body="", source="blog"):
    """從標題與內文抽取店名候選，回傳依信心排序的清單（可能為空）。"""
    candidates = {}
    title = title or ""
    body = body or ""
    district_hint = _district_in(title) or _district_in(body)

    for text in (body, title):
        for match in _LABELED_RE.finditer(text):
            _add(candidates, match.group(1), 0.95, "labeled", district_hint)

    for match in _QUOTED_RE.finditer(title):
        _add(candidates, match.group(1), 0.85, "quoted_title", district_hint)
    for match in _QUOTED_RE.finditer(body):
        _add(candidates, match.group(1), 0.72, "quoted_body", district_hint)

    for match in _ADDRESS_NEIGHBOR_RE.finditer(body):
        _add(candidates, match.group(1), 0.78, "address_neighbor",
             _district_in(match.group(2)) or district_hint)

    rest, brackets = _strip_bracket_prefix(title)
    rest = _QUOTED_RE.sub(lambda m: m.group(1), rest)  # 引號店名併入標題段，避免重複候選
    bracket_district = None
    for bracket in brackets:
        bracket_district = bracket_district or _district_in(bracket)
    rest, prefix_district, _scope = _location_prefix(rest)
    segments = [s.strip() for s in _SEPARATORS.split(rest) if s.strip()]
    # 「台北燒肉。信義新光三越A4-樂軒松阪亭」：。也是分隔符
    segments = [part.strip() for seg in segments for part in seg.split("。") if part.strip()]
    if segments:
        rule = "ptt_title" if source == "ptt" else "rss_title"
        chosen = None
        for segment in segments:
            if _is_location_segment(segment):
                continue
            cleaned, _branch = _clean_candidate(_name_from_segment(segment))
            if not _is_plausible_name(cleaned):
                continue
            chosen = segment
            break
        if chosen is None:
            chosen = segments[0]
        _add(candidates, _name_from_segment(chosen), 0.8, rule,
             prefix_district or bracket_district or district_hint)
        for segment in segments:
            found = _district_in(segment)
            if found:
                for entry in candidates.values():
                    entry["district"] = entry.get("district") or found

    if rest and not candidates:
        for word in CUISINE_WORDS:
            if rest.endswith(word) and len(rest) > len(word) + 1:
                _add(candidates, rest, 0.62, "cuisine_suffix", district_hint)
                break

    return sorted(candidates.values(), key=lambda c: -c["confidence"])


def extract_address(text):
    """抽取地址（供對應加權），抽不到回 None。"""
    match = _ADDRESS_RE.search(text or "")
    return match.group(1).strip() if match else None


def attach_extraction(items, min_confidence=0.6):
    """為沒有 restaurant_name 的文章抽店名並寫回 item。

    已帶 restaurant_name 者保留既有路徑（標記 extraction_rule='existing'）。
    抽不到或信心不足者 restaurant_name 留 None，由 build 進審核佇列。
    回傳 (extracted_count, no_name_items)。
    """
    extracted = 0
    no_name = []
    for item in items:
        item["scope"] = classify_scope(
            item.get("title", ""), item.get("body") or item.get("summary") or ""
        )
        if item.get("restaurant_name"):
            item.setdefault("extraction_rule", "existing")
            item.setdefault("extraction_confidence", 1.0)
            continue
        source = "ptt" if item.get("source") == "ptt" else "blog"
        body = item.get("body") or item.get("summary") or ""
        candidates = extract_candidates(item.get("title", ""), body, source=source)
        item["extraction_candidates"] = candidates
        if candidates and candidates[0]["confidence"] >= min_confidence:
            top = candidates[0]
            item["restaurant_name"] = top["name"]
            item["extraction_rule"] = top["rule"]
            item["extraction_confidence"] = top["confidence"]
            if top.get("branch") and not item.get("branch"):
                item["branch"] = top["branch"]
            if top.get("district") and not item.get("district"):
                item["district"] = top["district"]
            if not item.get("address"):
                address = extract_address(body)
                if address:
                    item["address"] = address
            extracted += 1
        else:
            item["restaurant_name"] = None
            no_name.append(item)
    return extracted, no_name
