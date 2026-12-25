"""每人費用：由食記、菜單、店型三種來源判斷，並保留判斷依據。

- stated：食記寫明單人花費或單人價（人均、每人、吃到飽、無菜單套餐），有金額。
- menu：由文中列出的餐點價格推估，只給級距不給金額；多人分食的店不推估。
- type：早餐、手搖飲、便當或平價連鎖店，推估 500 元以下。
- curated：data/curated.json 的 price_per_person，優先於其他來源。
判斷不出來就沒有價位，不猜。
"""
from __future__ import annotations

import re
import statistics
import unicodedata

from .matching import fold

LOW_MAX, MID_MAX = 500, 3000
MIN_AMOUNT, MAX_AMOUNT = 60, 20_000

_N = r"(?P<{}>\d{{1,2}},\d{{3}}|\d{{2,5}})(?![\d,]*\d)"
_CUR = r"(?:NT\$?|NTD|\$)?\s*"
_RANGE = _CUR + _N.format("a") + r"(?:\s*(?:元|塊)?\s*[-~–—至到]\s*" + _CUR + _N.format("b") + r")?"
# 「4個人吃了 2600」是整桌，所以前面不能是其他人數
_ONE = r"(?:人均|客單價?|平均\s*(?:每|一|1)\s*(?:個)?\s*人|每(?:個)?人|每\s*(?:一)?位|(?<![\d二兩三四五六七八九十百幾多])(?:一|1)\s*(?:個)?\s*(?:人|位))"
_UNIT = r"\s*(?P<unit>元|塊|多|出頭|初頭|不到|左右|上下|起|有找)?"

_PER_PERSON = re.compile(_ONE + r"(?P<gap>[^\d\n。!?;]{0,12}?)" + _RANGE + _UNIT)
_PER_SLASH = re.compile(_RANGE + r"\s*(?:元|塊)?\s*[/／]\s*(?:每|一|1)?\s*(?:人|位)(?!份)")
_SET = r"(?:吃到飽|無菜單|omakase|buffet|自助餐)"
_SET_BEFORE = re.compile(_SET + r"(?P<gap>[^\d\n。!?;]{0,12}?)" + _RANGE + r"\s*(?P<unit>元|塊|起)", re.I)
_SET_AFTER = re.compile(_RANGE + r"\s*(?P<unit>元|塊)?(?P<gap>[^\d\n。!?;]{0,10}?)" + _SET, re.I)
_ADULT = re.compile(r"(?:成人|大人|全票)(?P<gap>[^\d\n。!?;]{0,6}?)" + _RANGE + r"\s*(?P<unit>元|塊)?")
_MENU = re.compile(r"(?:NT\$?|NTD|\$)\s*(?P<c>\d{1,2},\d{3}|\d{2,5})(?!\d)|(?<![\d,.])(?P<d>\d{1,2},\d{3}|\d{2,5})\s*(?:元|塊)(?!\s*(?:起跳)?\s*(?:折|抵|優惠券))")

_RAISED = re.compile(r"\d\s*(?:元|塊)?\s*(?:調漲|漲價|漲)(?:到|至|成|為)\s*" + _CUR + r"(?P<c>\d{1,2},\d{3}|\d{3,5})(?!\d)")

# 不是餐點本身的費用，或不是一個人的份
_NOT_MEAL = re.compile(r"低消|最低消費|包廂|包場|訂金|訂位|鍋底|湯底|茶資|茶水|茶位|水資|白飯|清潔|服務費|開瓶|醬料|小菜|加價|加點|加購|"
                       r"加\s*$|(?<!差不)多\s*$|停車|折抵|優惠|現折|折價|省|送|禮券|紅包|外送|滿\s*$|兒童|小孩|孩童|幼兒|"
                       r"年前|以前|原價|罰|押金|飲料|酒水|住宿|入住|門票|車資|機票|薪|股")
_TOTAL = re.compile(r"整桌|一桌|桌菜|總共|合計|共\s*$")
# 「一人 $200 茶資」「滿 300 元低消」「1200 元的門檻」
_EXTRA_AFTER = re.compile(r"\s*(?:元|塊)?\s*的?\s*(?:茶資|茶水|低消|門檻|水資|清潔|開瓶|訂金|折|優惠|以上(?:送|免)|就能折)")
_SHARED = re.compile(r"合菜|熱炒|快炒|桌菜|辦桌|台菜|臺菜|川菜|湘菜|江浙|上海菜|客家|北方菜|北平|眷村|粵菜|港式飲茶|飲茶|"
                     r"烤鴨|海鮮餐廳|活海鮮|餐酒館|居酒屋|熱炒店|小館|食府|會館|多人|共享|分食")
_BUNDLE = re.compile(r"禮盒|伴手禮|團購|宅配|外帶一?整|一斤|每斤|一台斤|公斤|一盒|整顆|蛋糕")

LOW_TYPES = {"早餐", "手搖飲", "便當", "滷肉飯", "雞肉飯", "速食", "餃子", "牛肉麵", "麵食", "小吃",
             "三明治", "漢堡", "美食街"}
_BROAD_TYPES = {"中式", "台式", "美式", "日式"}
_UPSCALE = re.compile(r"飯店|酒店|會館|旅館|hotel", re.I)
LOW_CHAINS = {fold(n) for n in (
    "八方雲集", "四海遊龍", "星巴克", "路易莎咖啡", "路易莎", "西雅圖極品咖啡", "85度C", "丹堤咖啡", "cama café", "cama",
    "伯朗咖啡館", "摩斯漢堡", "麥當勞", "漢堡王", "肯德基", "頂呱呱", "胖老爹美式炸雞", "Subway", "必勝客", "拿坡里披薩",
    "達美樂", "達美樂披薩", "50嵐", "清心福全", "CoCo都可", "迷客夏", "可不可熟成紅茶", "天仁茗茶", "麥味登", "呷尚寶",
    "瑞麟美而美", "巨林美而美", "拉亞漢堡", "早安美芝城", "弘爺漢堡", "Qburger", "永和豆漿", "永和豆漿大王", "吉野家",
    "すき家", "SUKIYA", "三商巧福", "梁社漢排骨", "鬍鬚張", "溫州大餛飩", "三媽臭臭鍋", "大戸屋", "爭鮮", "Mister Donut")}


def tier(amount):
    return "low" if amount <= LOW_MAX else "mid" if amount <= MID_MAX else "high"


def _number(text):
    return int(text.replace(",", ""))


def _value(match):
    low = _number(match["a"])
    high = _number(match["b"]) if match["b"] else None
    if high and low < high <= low * 5:
        return round((low + high) / 2)
    return low


def _stated(text):
    """文中寫明的單人花費；同一篇可能寫好幾次，回傳 (金額, 是否明說一個人) 的清單。"""
    values = []
    for pattern in (_PER_PERSON, _PER_SLASH, _SET_BEFORE, _SET_AFTER, _ADULT):
        for match in pattern.finditer(text):
            # 只看同一個子句，前一句的「優惠」「總共」不影響這一句
            before = re.split(r"[,，。;!?\n]", text[max(0, match.start() - 10):match.start()])[-1]
            around = before + text[match.start():match.start("a")]
            explicit = pattern in (_PER_PERSON, _PER_SLASH)
            if not explicit and _TOTAL.search(around):
                continue
            after = text[match.end():match.end() + 8]
            if _NOT_MEAL.search(around) or _EXTRA_AFTER.match(after) or re.match(r"\s*(?:人|位|名|家|間|年|分|天|小時|號|坪|g|克|ml|種|道|歲|%)", after):
                continue
            bare = not re.search(r"\$|NT", match.group(0)) and not match.groupdict().get("unit")
            if bare and pattern is not _PER_SLASH:  # 「一個人 2026…」這類沒有幣別也沒有單位的數字
                continue
            values.append((_value(match), explicit))
    return [v for v in values if MIN_AMOUNT <= v[0] <= MAX_AMOUNT]


def menu_prices(text):
    found = []
    for match in _MENU.finditer(text):
        if _NOT_MEAL.search(text[max(0, match.start() - 8):match.start()]):
            continue
        value = _number(match["c"] or match["d"])
        if 15 <= value <= 5000:
            found.append(value)
    return found


def raised(title):
    """「從690元漲到1200元」：用漲價後的金額；標題沒這樣寫回 None。"""
    match = _RAISED.search(unicodedata.normalize("NFKC", title or ""))
    amount = _number(match["c"]) if match else 0
    return {"tier": tier(amount), "basis": "stated", "amount": amount} if MIN_AMOUNT <= amount <= MAX_AMOUNT else None


def extract(title, text):
    """由一篇食記判斷每人費用，回傳 {"tier", "basis"[, "amount"]} 或 None。"""
    title = unicodedata.normalize("NFKC", title or "")
    text = unicodedata.normalize("NFKC", text or "")
    if raised(title):
        return raised(title)
    stated = _stated(title) or _stated(text)
    items = menu_prices(text)
    if stated:
        amount = round(statistics.median([v for v, explicit in stated if explicit] or [v for v, _e in stated]))
        # 寫明的金額很小、又遠低於一般餐點時，多半是加購或單品
        if not (len(items) >= 5 and amount < 200 and amount < statistics.median(items) * 0.6):
            return {"tier": tier(amount), "basis": "stated", "amount": amount}
    if len(set(items)) < 3 or _SHARED.search(title) or len(_SHARED.findall(text)) >= 2 or _BUNDLE.search(title):
        return None
    typical = statistics.quantiles(items, n=4)[2]  # 第三四分位：主餐多半落在菜單較貴的一端
    if typical <= 350:
        return {"tier": "low", "basis": "menu"}
    if 650 <= typical <= 2000 and statistics.median(items) >= 380:
        return {"tier": "mid", "basis": "menu"}
    return None  # 落在 500 元附近，分不出哪一級


def for_restaurant(restaurant):
    """一家店的每人費用；依 curated > stated > menu > type 的順序採用。"""
    own = restaurant.get("price_per_person")
    if isinstance(own, (int, float)) and own > 0:
        note = {"note": restaurant["price_note"]} if restaurant.get("price_note") else {}
        return {"tier": tier(own), "basis": "curated", "amount": round(own), **note}
    found = [p["price"] for p in (restaurant.get("articles") or []) + (restaurant.get("ptt_posts") or [])
             if p.get("price")]
    amounts = [p["amount"] for p in found if p["basis"] == "stated"]
    if amounts:
        amount = round(statistics.median(amounts))
        return {"tier": tier(amount), "basis": "stated", "amount": amount}
    tiers = {p["tier"] for p in found}
    if len(tiers) == 1:
        return {"tier": tiers.pop(), "basis": "menu"}
    if tiers:  # 不同食記推估不一致
        return None
    name = restaurant.get("name") or ""
    if _UPSCALE.search(name):
        return None
    if restaurant.get("chain") and fold(name) in LOW_CHAINS:
        return {"tier": "low", "basis": "type"}
    cuisine = set(restaurant.get("cuisine") or ())
    if cuisine & LOW_TYPES and cuisine <= LOW_TYPES | _BROAD_TYPES:
        return {"tier": "low", "basis": "type"}
    return None
