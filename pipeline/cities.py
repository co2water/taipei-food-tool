"""涵蓋的城市與行政區，以及「市名＋區名」的解析。

程式裡的行政區名稱在所有城市之間不重複，所以只看行政區就知道是哪個市：
台中也有大安區，新竹市、台中市和台南市都有東區、北區，這些寫成「台中大安區」「新竹東區」，
其餘維持原名（「大安區」是台北的）。official() 還原成「台中市大安區」。
新竹市與新竹縣合成一個「新竹縣市」：食記標題多半只寫「新竹」，分不出市或縣。
"""
from __future__ import annotations

import re

CITIES = {
    "taipei": {
        "name": "台北市", "label": "台北", "osm_names": ("臺北市",),
        "areas": {"台北市": ("中正區", "大同區", "中山區", "松山區", "大安區", "萬華區",
                          "信義區", "士林區", "北投區", "內湖區", "南港區", "文山區")},
    },
    "new_taipei": {
        "name": "新北市", "label": "新北", "osm_names": ("新北市",),
        "areas": {"新北市": ("板橋區", "三重區", "中和區", "永和區", "新莊區", "新店區", "樹林區",
                          "鶯歌區", "三峽區", "淡水區", "汐止區", "瑞芳區", "土城區", "蘆洲區",
                          "五股區", "泰山區", "林口區", "深坑區", "石碇區", "坪林區", "三芝區",
                          "石門區", "八里區", "平溪區", "雙溪區", "貢寮區", "金山區", "萬里區",
                          "烏來區")},
    },
    "taoyuan": {
        "name": "桃園市", "label": "桃園", "osm_names": ("桃園市",),
        "areas": {"桃園市": ("桃園區", "中壢區", "平鎮區", "八德區", "楊梅區", "蘆竹區", "大溪區",
                          "龍潭區", "龜山區", "大園區", "觀音區", "新屋區", "復興區")},
    },
    "hsinchu": {
        "name": "新竹縣市", "label": "新竹", "osm_names": ("新竹市", "新竹縣"),
        "areas": {"新竹市": ("東區", "北區", "香山區"),
                  "新竹縣": ("竹北市", "竹東鎮", "新埔鎮", "關西鎮", "湖口鄉", "新豐鄉", "芎林鄉",
                          "橫山鄉", "北埔鄉", "寶山鄉", "峨眉鄉", "尖石鄉", "五峰鄉")},
    },
    "taichung": {
        "name": "台中市", "label": "台中", "osm_names": ("臺中市",),
        "areas": {"台中市": ("中區", "東區", "南區", "西區", "北區", "西屯區", "南屯區", "北屯區",
                          "豐原區", "東勢區", "大甲區", "清水區", "沙鹿區", "梧棲區", "后里區",
                          "神岡區", "潭子區", "大雅區", "新社區", "石岡區", "外埔區", "大安區",
                          "烏日區", "大肚區", "龍井區", "霧峰區", "太平區", "大里區", "和平區")},
    },
    "tainan": {
        "name": "台南市", "label": "台南", "osm_names": ("臺南市",),
        "areas": {"台南市": ("中西區", "東區", "南區", "北區", "安平區", "安南區", "永康區", "歸仁區",
                          "新化區", "左鎮區", "玉井區", "楠西區", "南化區", "仁德區", "關廟區", "龍崎區",
                          "官田區", "麻豆區", "佳里區", "西港區", "七股區", "將軍區", "學甲區", "北門區",
                          "新營區", "後壁區", "白河區", "東山區", "六甲區", "下營區", "柳營區", "鹽水區",
                          "善化區", "大內區", "山上區", "新市區", "安定區")},
    },
    "kaohsiung": {
        "name": "高雄市", "label": "高雄", "osm_names": ("高雄市",),
        "areas": {"高雄市": ("新興區", "前金區", "苓雅區", "鹽埕區", "鼓山區", "旗津區", "前鎮區", "三民區",
                          "楠梓區", "小港區", "左營區", "仁武區", "大社區", "岡山區", "路竹區", "阿蓮區",
                          "田寮區", "燕巢區", "橋頭區", "梓官區", "彌陀區", "永安區", "湖內區", "鳳山區",
                          "大寮區", "林園區", "鳥松區", "大樹區", "旗山區", "美濃區", "六龜區", "內門區",
                          "杉林區", "甲仙區", "桃源區", "那瑪夏區", "茂林區", "茄萣區")},
    },
    "yilan": {
        "name": "宜蘭縣", "label": "宜蘭", "osm_names": ("宜蘭縣",),
        "areas": {"宜蘭縣": ("宜蘭市", "羅東鎮", "蘇澳鎮", "頭城鎮", "礁溪鄉", "壯圍鄉", "員山鄉", "冬山鄉",
                          "五結鄉", "三星鄉", "大同鄉", "南澳鄉")},
    },
    "hualien": {
        "name": "花蓮縣", "label": "花蓮", "osm_names": ("花蓮縣",),
        "areas": {"花蓮縣": ("花蓮市", "鳳林鎮", "玉里鎮", "新城鄉", "吉安鄉", "壽豐鄉", "光復鄉", "豐濱鄉",
                          "瑞穗鄉", "富里鄉", "秀林鄉", "萬榮鄉", "卓溪鄉")},
    },
    "keelung": {
        "name": "基隆市", "label": "基隆", "osm_names": ("基隆市",),
        "areas": {"基隆市": ("仁愛區", "信義區", "中正區", "中山區", "安樂區", "暖暖區", "七堵區")},
    },
    "miaoli": {
        "name": "苗栗縣", "label": "苗栗", "osm_names": ("苗栗縣",),
        "areas": {"苗栗縣": ("苗栗市", "頭份市", "竹南鎮", "後龍鎮", "通霄鎮", "苑裡鎮", "卓蘭鎮", "造橋鄉",
                          "頭屋鄉", "公館鄉", "大湖鄉", "銅鑼鄉", "三義鄉", "西湖鄉", "南庄鄉", "三灣鄉",
                          "獅潭鄉", "泰安鄉")},
    },
    "nantou": {
        "name": "南投縣", "label": "南投", "osm_names": ("南投縣",),
        "areas": {"南投縣": ("南投市", "埔里鎮", "草屯鎮", "竹山鎮", "集集鎮", "名間鄉", "鹿谷鄉", "中寮鄉",
                          "魚池鄉", "國姓鄉", "水里鄉", "信義鄉", "仁愛鄉")},
    },
    "pingtung": {
        "name": "屏東縣", "label": "屏東", "osm_names": ("屏東縣",),
        "areas": {"屏東縣": ("屏東市", "潮州鎮", "東港鎮", "恆春鎮", "萬丹鄉", "長治鄉", "麟洛鄉", "九如鄉",
                          "里港鄉", "鹽埔鄉", "高樹鄉", "萬巒鄉", "內埔鄉", "竹田鄉", "新埤鄉", "枋寮鄉",
                          "新園鄉", "崁頂鄉", "林邊鄉", "南州鄉", "佳冬鄉", "琉球鄉", "車城鄉", "滿州鄉",
                          "枋山鄉", "三地門鄉", "霧台鄉", "瑪家鄉", "泰武鄉", "來義鄉", "春日鄉", "獅子鄉",
                          "牡丹鄉")},
    },
}
GENERIC = ("中區", "東區", "南區", "西區", "北區")  # 很多縣市都有，沒寫市名就不能判定
# 單獨出現時常是別的意思，標題裡要寫成「新北新店」「新店區」才算地名：
# 新店（新開的店）、金山（金山南路、舊金山）、石門（桃園石門水庫）、雙溪（士林外雙溪）、
# 楊梅（水果）、八德與復興與和平（台北的路名）、新埔（板橋的捷運站）、關西（日本）、龍井（茶）、
# 永康（台北永康街）、北門（台北的捷運站）、鹽水（鹽水雞）、關廟（關廟麵）、岡山與六甲與東山（日本）、三民（路名）、
# 三星（米其林三星、手機）、瑞穗（鮮奶）、光復（路名）、員山（中和的路名）、南澳（澳洲）、鳳林（高雄的路名）、
# 暖暖（形容詞）、公館與西湖與大湖（台北的捷運站和地名）、銅鑼（銅鑼燒）、通霄（通宵）、潮州（潮州菜）、琉球與春日（日本）……
AMBIGUOUS_SHORT = (
    "新店", "金山", "萬里", "石門", "泰山", "雙溪",
    "楊梅", "八德", "觀音", "新屋", "復興", "香山", "新埔", "關西", "新豐", "橫山", "寶山", "峨眉", "五峰",
    "太平", "東勢", "和平", "新社", "大雅", "大肚", "龍井", "清水",
    "中西", "安南", "永康", "玉井", "南化", "仁德", "關廟", "麻豆", "西港", "將軍", "北門", "後壁", "白河",
    "東山", "六甲", "鹽水", "大內", "山上", "新市", "安定",
    "新興", "三民", "大社", "岡山", "阿蓮", "田寮", "橋頭", "彌陀", "永安", "湖內", "林園", "大樹", "美濃",
    "內門", "杉林", "甲仙", "桃源", "茂林",
    "員山", "三星", "南澳", "鳳林", "玉里", "新城", "光復", "瑞穗", "富里", "秀林", "萬榮",
    "仁愛", "安樂", "暖暖", "通霄", "造橋", "公館", "大湖", "銅鑼", "西湖", "三灣", "泰安",
    "竹山", "名間", "中寮", "魚池", "國姓", "水里",
    "潮州", "長治", "九如", "高樹", "內埔", "竹田", "新園", "林邊", "南州", "琉球", "車城", "滿州", "枋山",
    "泰武", "來義", "春日", "獅子", "牡丹")
# 比鄉鎮名更常用的地名
LANDMARKS = {"小琉球": "琉球鄉", "墾丁": "恆春鎮", "日月潭": "魚池鄉", "清境": "仁愛鄉"}

CITY_NAMES = {key: city["name"] for key, city in CITIES.items()}
DISTRICT_CITY, OFFICIAL, _IN_CITY = {}, {}, {}
RAW = {}  # 沒寫市名時的「大安區」是哪一個：先列的城市優先；東區、北區之類不收
for _key, _city in CITIES.items():
    for _area, _names in _city["areas"].items():
        for _raw in _names:
            _name = _city["label"] + _raw if _raw in GENERIC or _raw in RAW else _raw
            DISTRICT_CITY[_name] = _key
            OFFICIAL[_name] = _area + _raw
            _IN_CITY[_key, _raw] = _name
            if _raw not in GENERIC:
                _IN_CITY[_key, _raw[:-1]] = _name
                RAW.setdefault(_raw, _name)
for _city in CITIES.values():
    _city["districts"] = tuple(d for d, key in DISTRICT_CITY.items() if CITIES[key] is _city)
ALL_DISTRICTS = tuple(DISTRICT_CITY)
_LABELS = {city["label"] for city in CITIES.values()}
# 板橋 -> 板橋區；「桃園」單獨出現是指整個市
SHORT = {}  # 「大同」是台北大同區，不是宜蘭大同鄉：先列的城市優先
for _raw, _name in RAW.items():
    if _raw[:-1] not in _LABELS:
        SHORT.setdefault(_raw[:-1], _name)
for _short, _name in LANDMARKS.items():
    SHORT[_short] = _IN_CITY[DISTRICT_CITY[_name], _short] = _name
SAFE_SHORT = {s: d for s, d in SHORT.items() if s not in AMBIGUOUS_SHORT}

# 市名的各種寫法 -> 城市代碼
CITY_PREFIX = {}
for _key, _city in CITIES.items():
    for _text in (*_city["areas"], _city["label"]):
        CITY_PREFIX[_text] = CITY_PREFIX[_text.replace("台", "臺")] = _key
for _old, _key in (("台北縣", "new_taipei"), ("桃園縣", "taoyuan"), ("台中縣", "taichung"),
                   ("台南縣", "tainan"), ("高雄縣", "kaohsiung")):  # 升格前的舊寫法
    CITY_PREFIX[_old] = CITY_PREFIX[_old.replace("台", "臺")] = _key
# 「台北橋」在三重與大同區之間（捷運台北橋站在三重），不當成台北市；「新北投」在台北市北投區；
# 「基隆路」在台北；「新竹市場」「台中市區」的市不是市名的一部分
_NOT_CITY = {"台北": "(?!橋)", "臺北": "(?!橋)", "新北": "(?!投)", "基隆": "(?![路河])"}
CITY_ALT = "(?:%s)" % "|".join(
    p + ("(?![場區集])" if len(p) == 3 else _NOT_CITY.get(p, "")) for p in sorted(CITY_PREFIX, key=len, reverse=True))
AREA_ALT = "|".join(p for p in CITY_PREFIX if len(p) == 3)  # 台北市、新竹縣：門牌裡的寫法
RAW_ALT = "|".join(sorted({raw for city in CITIES.values() for names in city["areas"].values() for raw in names}
                         | {"霧臺鄉"}, key=len, reverse=True))
# 標題裡的區名：東區、北區要寫「區」，其餘可只寫「板橋」；也接受舊寫法「中壢市」。
# 「台北信義路」「台中大雅路」是路名，不是信義區、大雅區
_NOT_PLACE = {"太平": "(?!洋)", "中西": "(?!式|合|餐|點|料|日)",  # 太平洋百貨、中西式早餐
              # 「台南 東山鴨頭」「高雄 美濃粄條」是料理或店名，店不一定在那一區
              "東山": "(?!鴨頭)", "將軍": "(?!牛肉)", "美濃": "(?!粄條)", "岡山": "(?!羊肉)", "鹽水": "(?!意麵|雞)",
              "關廟": "(?!麵)", "麻豆": "(?!碗粿)",
              "三星": "(?!蔥|葱|卜肉)", "玉里": "(?!麵|橋頭|臭豆腐)", "瑞穗": "(?!鮮奶|鮮乳|牛奶|牛乳|牧場)",
              "大湖": "(?!草莓|公園)", "銅鑼": "(?!燒)", "埔里": "(?!米粉|酒)", "鹿谷": "(?!烏龍|凍頂)", "竹山": "(?!番薯|蕃薯|地瓜)",
              "東港": "(?!鮪魚|黑鮪魚|旗魚|櫻花蝦|雙糕潤|肉粿|飯湯|生魚片|海鮮|海產|餃子)", "潮州": "(?!菜|料理|滷|砂鍋|粥|牛肉|冷熱冰|燒冷冰)",
              "萬巒": "(?!豬腳)", "里港": "(?!餛飩|豬腳)", "萬丹": "(?!紅豆|鮮奶|鮮乳|牛奶)", "恆春": "(?!綠豆蒜)", "車城": "(?!綠豆蒜|鴨蛋)",
              "獅子": "(?!頭)", "牡丹": "(?!蝦)"}
PLACE_ALT = "(?P<raw>%s)|(?P<short>%s)(?P<suffix>[區市鎮鄉](?!場)|(?![東西南北]?[一二三四五]?[路街]))" % (
    "|".join(GENERIC), "|".join(
        s + _NOT_PLACE.get(s, "") for s in sorted({raw[:-1] for raw in RAW} | set(LANDMARKS), key=len, reverse=True)))

# 沒寫市名、單看區名：「台中西區」裡的「中西區」不是台南的；「某某大社區」「淡海新市區」不是區名
_RAW_GUARD = {"中西區": "(?<![台臺])", "大社區": "(?<![一-鿿])", "新市區": "(?<![一-鿿])"}
RAW_RE = re.compile("|".join(_RAW_GUARD.get(raw, "") + raw for raw in RAW))


def city_of(district):
    """行政區所屬城市代碼（taipei、new_taipei…）；不認得回 None。"""
    return DISTRICT_CITY.get(district)


def city_name(key):
    return CITY_NAMES.get(key)


def official(district):
    """「台中大安區」-> 「台中市大安區」、「竹北市」-> 「新竹縣竹北市」。"""
    return OFFICIAL.get(district)


def resolve(city, name):
    """某個城市裡的「東區」「大安區」「大安」是哪一個行政區；那個城市沒有就回 None。"""
    return _IN_CITY.get((city, (name or "").replace("臺", "台")))


def resolve_match(prefix, match, separated):
    """標題「市名＋區名」配到的行政區；區名不屬於那個市時回 None。

    「台北板橋 某店」是口語寫法，以區為準；但「台北 永和豆漿」「台北新店（新開的店）」「新北中山路」
    都不是那個區：只有台北配新北時採用，而且要寫「區」，或區名後面有分隔符且不是容易誤會的短稱。
    """
    city, short = CITY_PREFIX[prefix], match.group("short")
    found = resolve(city, match.group("raw") or short)
    if found or not short or city != "taipei":
        return found
    other = resolve("new_taipei", short)
    clear = match.group("suffix") == "區" or separated and short not in AMBIGUOUS_SHORT
    return other if clear else None


def district_in_address(address):
    """地址裡的行政區（「台中市西區…」-> 台中西區）；沒寫市名時東區、北區之類不判定。"""
    text = (address or "").replace("臺", "台")
    match = re.search(rf"({AREA_ALT})\s*({RAW_ALT})", text)
    if match:
        return resolve(CITY_PREFIX[match.group(1)], match.group(2))
    other = re.search(r"[一-鿿]{2}[市縣]", text)
    if other and other.group(0) not in CITY_PREFIX and other.group(0) not in RAW:
        return None
    found = RAW_RE.search(text)
    return RAW[found.group(0)] if found else None
