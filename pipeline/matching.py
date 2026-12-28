"""實體對應：把食記 / PTT 文章對應到正確的餐廳（含分店）。

信心分數由店名相似度、地址相似度、座標距離加權；
低於門檻者進人工審核佇列，不自動歸戶（PTT 門檻預設 0.93）。
"""
from __future__ import annotations

import difflib
import functools
import math
import re
import unicodedata

from .cities import CITIES, city_of

_CHAR_MAP = {
    "臺": "台", "麵": "面", "館": "馆", "廳": "厅", "飯": "饭", "燒": "烧",
    "鍋": "锅", "湯": "汤", "雞": "鸡", "魚": "鱼", "蝦": "虾", "豬": "猪",
    "點": "点", "飲": "饮", "餃": "饺", "餅": "饼", "醬": "酱", "鹽": "盐",
    "樂": "乐", "園": "园", "廣": "广", "東": "东", "門": "门", "車": "车",
    "裡": "里", "這": "这", "個": "个", "們": "们", "愛": "爱", "記": "记",
    "範": "范", "島": "岛", "語": "语",
}

_BRANCH_SUFFIXES = ["旗艦店", "總店", "本店", "分店", "概念店", "專門店"]
# 分店名只認地名：不分青紅皂白切掉「○○店」會把「西門麵店」變成「西門」、
# 「鼎泰豐天母店」變成「鼎泰」，前者誤配、後者漏配
_PLACE_WORDS = (
    "中正", "大同", "中山", "松山", "大安", "萬華", "信義", "士林", "北投", "內湖", "南港",
    "文山", "台北", "臺北", "天母", "忠孝", "敦化", "敦南", "敦北", "南京", "復興", "民生",
    "西門", "公館", "古亭", "東門", "永康", "松高", "市府", "南西", "石牌", "景美", "木柵",
    "重慶", "光復", "站前", "北車", "微風", "統一時代", "新光三越", "誠品", "大巨蛋", "小巨蛋",
    "艋舺", "東湖", "西湖", "港墘", "劍潭", "圓山", "行天宮", "松江", "長春", "吉林", "林森",
    "八德", "仁愛", "和平", "師大", "台大", "羅斯福", "新生", "六張犁", "通化", "臨江", "永春",
    "康寧", "成功", "文德", "關渡", "明德", "芝山", "社子", "延平", "迪化", "寧夏", "雙連",
    "民權", "大直", "三民", "南山", "漢來", "德惠", "延吉", "安和", "館前", "衡陽", "北醫",
    "建國", "民族", "承德", "基隆路", "東區", "車站", "百貨", "sogo", "南門", "北門",
    # 新北市：永和、新店、金山之類也是常見店名開頭（永和豆漿、新店開幕），不列
    "新北", "板橋", "三重", "中和", "新莊", "樹林", "鶯歌", "三峽", "淡水", "汐止", "瑞芳",
    "土城", "蘆洲", "五股", "林口", "深坑", "石碇", "坪林", "三芝", "八里", "平溪", "貢寮",
    "烏來", "府中", "新埔", "江子翠", "頂溪", "南勢角", "景安", "大坪林", "七張", "環球",
    "頭前庄", "輔大", "丹鳳", "迴龍", "頂埔", "新板", "大遠百", "竹圍", "紅樹林",
    # 桃園、新竹、台中
    "桃園", "中壢", "平鎮", "蘆竹", "南崁", "龜山", "大園", "龍潭", "青埔", "藝文", "新竹", "竹北", "竹東", "湖口",
    "巨城", "竹科", "台中", "臺中", "豐原", "北屯", "西屯", "南屯", "大里", "霧峰", "烏日", "沙鹿", "潭子", "大甲",
    "逢甲", "一中", "勤美", "中友", "崇德", "公益", "文心", "漢口", "中科", "水湳", "高鐵",
    "台南", "臺南", "高雄", "宜蘭", "花蓮", "基隆", "苗栗", "南投", "屏東", "彰化", "雲林", "嘉義", "台東", "臺東", "澎湖", "金門", "馬祖",
)
# 台南、高雄和外圍縣市的地名只用來切分店名；「安平豆花」「三多」本身就是店名，不能當成沒有辨識力的詞
_SOUTH_WORDS = (
    "安平", "新營", "善化", "佳里", "歸仁", "成大", "南紡", "海安", "赤崁", "南科", "左營", "鳳山",
    "鼓山", "楠梓", "苓雅", "前鎮", "鹽埕", "小港", "岡山", "旗津", "三多", "巨蛋", "夢時代", "義大世界", "瑞豐", "駁二", "西子灣",
    "美術館", "文化中心", "六合", "美麗島",
    "羅東", "礁溪", "蘇澳", "頭城", "壯圍", "員山", "冬山", "五結", "吉安", "壽豐", "新城", "玉里", "瑞穗", "鳳林",
    "七堵", "暖暖", "頭份", "竹南", "後龍", "苑裡", "通霄", "三義", "南庄", "埔里", "草屯", "竹山", "集集", "日月潭", "清境",
    "東港", "恆春", "墾丁", "小琉球", "枋寮", "內埔", "萬丹",
    "員林", "鹿港", "溪湖", "北斗", "田中", "二林", "社頭", "斗六", "斗南", "虎尾", "西螺", "北港", "古坑", "麥寮",
    "民雄", "朴子", "太保", "大林", "水上", "中埔", "竹崎", "阿里山", "池上", "關山", "鹿野", "卑南", "知本", "都蘭", "長濱", "綠島", "蘭嶼",
    "馬公", "湖西", "西嶼", "吉貝", "金城", "金湖", "金沙", "金寧", "烈嶼", "小金門", "南竿", "北竿", "東引", "莒光",
)
_BRANCH_TAIL_RE = re.compile(
    r"^(?P<core>.{2,}?)(?P<branch>(?:%s)+(?:路|街)?[一二三四五六七]?(?:段)?(?:創始|旗艦|首)?店)$"
    % "|".join(sorted(_PLACE_WORDS + _SOUTH_WORDS, key=len, reverse=True)), re.I)

# 只說明「賣什麼」的詞：整個店名只剩這些就沒有辨識力，不能拿來歸戶
_GENERIC_WORDS = (
    "印度", "泰國", "泰式", "越南", "越式", "日本", "日式", "韓國", "韓式", "義大利", "義式",
    "土耳其", "陝西", "四川", "港式", "廣式", "客家", "台式", "美式", "法式", "中式", "西式",
    "飲茶", "料理", "餐廳", "餐酒館", "餐館", "小館", "食堂", "廚房", "酒吧", "咖啡館", "咖啡廳",
    "咖啡", "麵館", "麵坊", "義麵坊", "麵店", "麵食", "川菜", "台菜", "潛艇堡", "料亭", "鐵板燒",
    "鐵板", "牛排館", "牛排", "火鍋", "鍋物", "拉麵", "燒肉", "燒烤", "烤肉", "串燒", "居酒屋",
    "壽司", "河粉", "牛肉麵", "水餃", "豆花", "豆漿", "早午餐", "早餐店", "早餐", "便當", "自助餐",
    "吃到飽", "煲仔飯", "滷味", "小吃店", "小吃", "美食", "漢堡", "披薩", "甜點", "烘焙", "熱炒",
    "海鮮", "素食", "蔬食", "鵝肉", "切仔麵", "丼飯", "石頭火鍋", "廣東", "潮州", "港潮", "江浙", "上海", "專賣店", "專門店", "健康餐",
    "restaurant", "cafe", "café", "coffee", "bistro", "bar", "kitchen", "turkish", "thai",
    "burger", "pizza", "ramen", "steakhouse", "taipei",
)
_FAR_PLACES = ("北海道", "旭川", "東京", "大阪", "京都", "沖繩", "福岡", "香港", "成都", "上海")
_PUNCT_RE = re.compile(r"[\s\-_·・,，。、:：;；!！?？'\"()\[\]{}<>/\\|@#$%^&*+=~`]+")


@functools.lru_cache(maxsize=None)
def normalize_name(name):
    """店名正規化：全半形、繁簡常見字、去括號註記與分店後綴、去標點空白、英文小寫。"""
    if not name:
        return ""
    text = unicodedata.normalize("NFKC", str(name)).lower()
    text = "".join(_CHAR_MAP.get(ch, ch) for ch in text)
    text = re.sub(r"[（(【\[][^）)】\]]*[）)】\]]", "", text)
    for suffix in _BRANCH_SUFFIXES:
        normalized_suffix = "".join(_CHAR_MAP.get(ch, ch) for ch in suffix)
        if text.endswith(normalized_suffix):
            text = text[: -len(normalized_suffix)]
    text = split_branch(_PUNCT_RE.sub("", text))[0]
    return text


def _fold(word):
    return "".join(_CHAR_MAP.get(ch, ch) for ch in word.lower())


_FOLDED_BRANCH_RE = re.compile(
    "".join(_CHAR_MAP.get(ch, ch) for ch in _BRANCH_TAIL_RE.pattern), re.I)
_FOLDED_GENERIC_RE = re.compile(
    "(?:%s)+" % "|".join(re.escape(_fold(w))
                          for w in sorted(_GENERIC_WORDS + _PLACE_WORDS + _FAR_PLACES,
                                          key=len, reverse=True)))


_LEADING_PLACE_RE = re.compile(
    "(?:%s)" % "|".join(re.escape(_fold(w)) for w in sorted(_PLACE_WORDS, key=len, reverse=True)))


def only_compared(name, title):
    """標題只拿這家店來比較或指路（「有贏青菜園」「阿璋肉圓旁」），寫的是別家。"""
    found = [(title[:m.start()], title[m.end():]) for m in re.finditer(re.escape(name), title)]
    return bool(found) and all(re.search("(?:贏|不輸|勝過|打敗|超越|媲美|(?<!必)比)[「『【 ]?$", before)
                               or re.match("[」』】 ]?(?:旁(?!聽)|隔壁|對面)", after) for before, after in found)


def fold(text):
    """字形正規化（全半形、繁簡常見字、大小寫），不去分店、不去括號。"""
    text = _fold(unicodedata.normalize("NFKC", str(text or "")))
    return _PUNCT_RE.sub("", text)


def leading_place(folded):
    """已 fold 的字串開頭若是地名就回傳該地名。"""
    match = _LEADING_PLACE_RE.match(folded)
    return match.group(0) if match else None


def has_place(folded):
    """已 fold 的字串裡有沒有地名（分店名多半帶地名，「老店」「便當店」沒有）。"""
    return bool(_LEADING_PLACE_RE.search(folded))


def split_branch(name):
    """「鼎泰豐天母店」-> (「鼎泰豐」, 「天母店」)；尾巴不是地名就不切。"""
    for pattern in (_BRANCH_TAIL_RE, _FOLDED_BRANCH_RE):
        match = pattern.match(name or "")
        if match:
            return match.group("core"), match.group("branch")
    return name, None


def is_generic(normalized):
    """正規化後的店名是否只剩地名或「賣什麼」（如「西門」「公館食堂」「日本料理」）。"""
    return bool(_FOLDED_GENERIC_RE.fullmatch(normalized or ""))


def _differs_only_by_type(a, b):
    """「磐石坊」與「磐石坊印度料理」：多出來的部分只是料理或店型。"""
    short, long = sorted((a, b), key=len)
    return (len(short) >= 2 and long.startswith(short) and not is_generic(short)
            and is_generic(long[len(short):]))


TWO_CHAR_TYPE = 0.93  # 兩個字的店名，只差料理或店型


def _bigrams(text):
    return {text[i:i + 2] for i in range(len(text) - 1)} or {text}


def name_similarity(a, b):
    """0~1 店名相似度：difflib 序列比 + 字元 bigram Jaccard。"""
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if _differs_only_by_type(na, nb):
        return 0.95 if min(len(na), len(nb)) >= 3 else TWO_CHAR_TYPE
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ba, bb = _bigrams(na), _bigrams(nb)
    jaccard = len(ba & bb) / len(ba | bb) if (ba | bb) else 0.0
    containment = 1.0 if (na in nb or nb in na) else 0.0
    return max(seq, jaccard, 0.85 * containment)


def haversine_m(lat1, lng1, lat2, lng2):
    """兩座標距離（公尺）。任一為 None 回傳 None。"""
    if None in (lat1, lng1, lat2, lng2):
        return None
    radius = 6_371_000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def _distance_score(distance_m):
    if distance_m is None:
        return None
    if distance_m <= 100:
        return 1.0
    if distance_m <= 500:
        return 0.8
    if distance_m <= 2000:
        return 0.4
    return 0.0


def confidence(item, restaurant):
    """計算文章 item 對應到 restaurant 的信心分數 0~1。"""
    return max(0.0, min(1.0, _raw_confidence(item, restaurant)))


def _raw_confidence(item, restaurant):
    """未截到 0~1 的分數，供同名分店之間排序（分店相符可超過 1）。

    item 需有 restaurant_name，可選 address / lat / lng / district / branch。
    """
    candidate_name = item.get("restaurant_name") or ""
    name_score = name_similarity(candidate_name, restaurant.get("name", ""))
    if is_generic(normalize_name(candidate_name)):
        name_score = min(name_score, 0.5)
    if name_score == TWO_CHAR_TYPE and not item.get("district"):  # 只寫「新竹迎曦」：是飯店，不是竹東的「迎曦早餐」
        name_score = 0.8
    branch = restaurant.get("branch") or split_branch(restaurant.get("name"))[1]
    item_branch = item.get("branch") or split_branch(candidate_name)[1]
    branch_bonus = 0.0
    if branch and item_branch:
        nb, nib = normalize_name(branch), normalize_name(item_branch)
        # 「大巨蛋店」vs「台北大巨蛋店」視為同一分店（包含關係）
        same = nb == nib or (nb and nib and (nb in nib or nib in nb))
        branch_bonus = 0.05 if same else -0.15
    elif (item_branch and item_branch not in _BRANCH_SUFFIXES and not branch
          and not item.get("district")):
        branch_bonus = -0.1  # 文章指明分店，但我方資料看不出是哪一家，交人工確認

    parts = [(name_score, 0.7)]
    if item.get("address") and restaurant.get("address"):
        addr_score = difflib.SequenceMatcher(
            None,
            normalize_name(item["address"]),
            normalize_name(restaurant["address"]),
        ).ratio()
        parts.append((addr_score, 0.15))
    dist_score = _distance_score(
        haversine_m(item.get("lat"), item.get("lng"), restaurant.get("lat"), restaurant.get("lng"))
    )
    if dist_score is not None:
        parts.append((dist_score, 0.15))
    if item.get("district") and restaurant.get("district"):
        parts.append((1.0 if item["district"] == restaurant["district"] else 0.0, 0.1))

    total_weight = sum(w for _, w in parts)
    return sum(s * w for s, w in parts) / total_weight + branch_bonus


SAME_PLACE_M = 150  # 並列第一但都在這個距離內，視為同一處的重複資料


def _is_ambiguous(best, rivals):
    """同名分店分數並列、又不在同一處時，無法判斷是哪一家。"""
    for rival in rivals:
        distance = haversine_m(best.get("lat"), best.get("lng"),
                               rival.get("lat"), rival.get("lng"))
        if distance is None or distance > SAME_PLACE_M:
            return True
    return False


def match_items(items, restaurants, threshold=0.85):
    """把 items 對應到 restaurants。

    回傳 (matched, review_queue)：matched 為 [(item, restaurant, score)]，
    未達門檻者進 review_queue（含最佳候選與分數供人工判斷）。
    """
    # 以店名雙字組建索引，只比對至少共用一組的店（四萬家時逐家比太慢）
    index = {}
    for position, restaurant in enumerate(restaurants):
        for gram in _bigrams(normalize_name(restaurant.get("name", ""))):
            index.setdefault(gram, []).append(position)

    matched, queue = [], []
    for item in items:
        best, best_raw, rivals = None, -1.0, []
        grams = _bigrams(normalize_name(item.get("restaurant_name") or ""))
        city = city_of(item.get("district")) or (
            item.get("scope") if item.get("scope") in CITIES else None)
        for position in sorted({p for gram in grams for p in index.get(gram, ())}):
            restaurant = restaurants[position]
            if city and city_of(restaurant.get("district")) not in (None, city):
                continue  # 文章寫明是哪個市，另一個市的同名店不比
            raw = _raw_confidence(item, restaurant)
            if raw > best_raw + 1e-9:
                best, best_raw, rivals = restaurant, raw, []
            elif abs(raw - best_raw) <= 1e-9:
                rivals.append(restaurant)
        best_score = max(0.0, min(1.0, best_raw))
        ambiguous = best is not None and _is_ambiguous(best, rivals)
        if best is not None and best_score >= threshold and not ambiguous:
            matched.append((item, best, round(best_score, 4)))
        else:
            queue.append({
                "item": item,
                "best_candidate_id": best.get("id") if best else None,
                "best_candidate_name": best.get("name") if best else None,
                "confidence": round(best_score, 4),
                "threshold": threshold,
                "reason": ("no_candidate" if not restaurants
                           else "below_threshold" if best_score < threshold
                           else "ambiguous_branch"),
            })
    return matched, queue
