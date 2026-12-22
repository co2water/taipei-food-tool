"""涵蓋的城市與行政區：台北市 12 區、新北市 29 區（兩市沒有同名的區）。"""
from __future__ import annotations

CITIES = {
    "taipei": {
        "name": "台北市",
        "osm_name": "臺北市",
        "districts": ("中正區", "大同區", "中山區", "松山區", "大安區", "萬華區",
                      "信義區", "士林區", "北投區", "內湖區", "南港區", "文山區"),
    },
    "new_taipei": {
        "name": "新北市",
        "osm_name": "新北市",
        "districts": ("板橋區", "三重區", "中和區", "永和區", "新莊區", "新店區", "樹林區",
                      "鶯歌區", "三峽區", "淡水區", "汐止區", "瑞芳區", "土城區", "蘆洲區",
                      "五股區", "泰山區", "林口區", "深坑區", "石碇區", "坪林區", "三芝區",
                      "石門區", "八里區", "平溪區", "雙溪區", "貢寮區", "金山區", "萬里區",
                      "烏來區"),
    },
}
# 單獨出現時常是別的意思，標題裡要寫成「新北新店」「新店區」才算地名：
# 新店（新開的店）、金山（金山南路、舊金山）、萬里（萬里長城）、石門（桃園石門水庫）、
# 泰山（山東泰山）、雙溪（士林外雙溪）
AMBIGUOUS_SHORT = ("新店", "金山", "萬里", "石門", "泰山", "雙溪")

DISTRICT_CITY = {d: key for key, city in CITIES.items() for d in city["districts"]}
ALL_DISTRICTS = tuple(DISTRICT_CITY)
CITY_NAMES = {key: city["name"] for key, city in CITIES.items()}
SHORT = {d[:-1]: d for d in ALL_DISTRICTS}  # 板橋 -> 板橋區
SAFE_SHORT = {s: d for s, d in SHORT.items() if s not in AMBIGUOUS_SHORT}


def city_of(district):
    """行政區所屬城市代碼（taipei / new_taipei）；不認得回 None。"""
    return DISTRICT_CITY.get(district)


def city_name(key):
    return CITY_NAMES.get(key)
