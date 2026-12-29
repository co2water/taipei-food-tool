"""各區推薦：每個行政區挑 10 家，依據是米其林獎項與近一年有幾位作者寫過。

這是「有評審認可或有人寫過」的整理，不是評分；規則寫在 SCORE 與 pick()，頁面上也照實說明。
地圖上沒有的店也能入選：data/recommend.json 有整理過的店名，或同一門牌有兩位作者寫了同一個店名。
每次建置重算；食記滿一年退出資料、店家歇業後，會自動換成別家，湊不滿 10 家就少列。
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from . import addresses, matching, tidy

PATH = Path(__file__).resolve().parent.parent / "data" / "recommend.json"
CITIES = ("台北市", "新北市", "基隆市", "桃園市", "新竹縣市", "苗栗縣", "台中市", "彰化縣", "南投縣",
          "雲林縣", "嘉義縣市", "台南市", "高雄市", "屏東縣", "宜蘭縣", "花蓮縣", "台東縣",
          "澎湖縣", "金門縣", "連江縣")  # 頁面按鈕照這個順序，和上方的城市按鈕一致
PER_DISTRICT = 10
MAX_STARRED = 3  # 每區最多幾家星級餐廳，避免整區都是高價位
AWARD_SCORE = {"star3": 3.0, "star2": 2.7, "star1": 2.4, "bib": 2.4, "selected": 1.5}
AUTHOR_SCORE = (0.0, 1.0, 2.3, 3.3)  # 三位以上同分
# 只有米其林、近一年沒人寫過的店最多 4 家，免得整區都照抄指南；第 3 家起排在有兩位作者寫過的店之後
MAX_UNWRITTEN, UNWRITTEN_FIRST = 4, 2
MAX_POSTS = 3
_NOT_MEAL = {"甜點", "冰品", "咖啡", "手搖飲", "茶飲", "烘焙", "酒吧", "美食街"}
_NOT_MEAL_RE = re.compile("撞球|沙琪瑪|粳粽|咖啡|coffee|caf[eé]|蛋糕|甜點|冰品|冰店|刨冰|豆花|湯圓|圓仔|麻糬|紅茶|紅豆餅|手搖|千層|冰淇淋|霜淇淋|粉圓|可麗餅|蛋黃酥|菱角酥|白糖粿|[番蕃]薯椪|金木犀|冰[菓果]|綠豆[沙蒜饌]|麻花捲|粉粿|[剉挫銼]冰|牛奶冰|芒果冰|冰棒|泡泡冰|牛舌餅|喜餅|糕餅|甜甜圈|珈琲|抹茶|紅豆湯|職工福利社|(?<!法國)麵包|玉米(?!濃湯|餅)|烘焙|伴手禮", re.I)
_LIKED_RE = re.compile("(?:不|沒|零|無|免|拒)(?:會|有|曾)?(?:讓|令)?(?:人|我|你)?(?:踩雷|地雷|失望)")  # 「不踩雷」是稱讚
_DISLIKED_RE = re.compile("難吃|失望|不推|踩雷|地雷|雷店|(?:[最很超好真太]|有夠|超級)雷(?![夢射同達])|食物中毒|不會再")
_TRIP_RE = re.compile("[一二三兩]日遊|住宿|花季(?:起跑|開跑|登場)|(?<!周邊)景點(?!【|熱門(?:熱炒|餐廳|小吃))|婚宴場地")  # 遊記順帶提到的店，或寫的是場地不是吃飯；「周邊景點」「景點【店名】」是單店食記
_PROMO_RE = re.compile("(?:訂房|折扣|優惠)代?碼|年菜預[購定訂]")  # 帶折扣碼的多半是合作文；年菜預購寫的是宅配組合，不是到店吃飯
_NAMED_RE = re.compile("[^》]{2,24}》")  # 「店名》…景點推薦」開頭就寫明是哪家店，不是遊記
_LIST_RE = re.compile("精選[二兩三四五六七八九十]+[家間]|[三四五六七八九十]大(?:美食|小吃|名店)")  # 一篇寫好幾家店
_MANY_RE = re.compile("懶人包|地圖|比較|評比|總整理|年菜|圍爐|top|vs|[0-9]+ ?[多幾]?[家間個]", re.I)  # 真的寫好幾家店的標題
_CLOSED_RE = re.compile("歇業|停業")  # 標題註明「(已歇業)」
_BRACKET_RE = re.compile(r"[【\[][^】\]]*[】\]]")
_SPLIT_RE = re.compile(r"[｜|，,。.！!？?：:；;~～\-–—－（(）)「」『』《》/／]+")
# 店名裡不會出現、但兩篇標題都可能有的字眼
_NOT_NAME_RE = re.compile("美食|推薦|台北|桃園|新竹|台中|台南|高雄|宜蘭|花蓮|屏東|基隆|苗栗|彰化|南投|雲林|嘉義|台東|澎湖|金門|馬祖|馬公|必吃|必點|菜單|老店|老字號|人氣|米其林|必比登|捷運|排隊|在地|隱藏|吃到飽|[一-鿿]區|食記|名店|小時|漢神|洲際|中壢|停車|時鐘|免費|日本牧場|直營|新光|凹子底|左營|建業新村")
# 同一門牌裡有很多家店的地方
_PLACE_END_RE = re.compile("(?:站|家|夜市|市場|市集|商圈|飯店|酒店|百貨|購物中心|巨城|lalaport|三井|outlet|夢時代|巨蛋|廟|廣場|大樓|車站|路|街|[a-z]館|旁)$|^.{2}旗艦店$", re.I)


def load(path=PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _plain(text):
    """小寫、全形轉半形、臺轉台；保留空格，英文店名才拆得開。"""
    return unicodedata.normalize("NFKC", text or "").lower().replace("臺", "台")


def author(post):
    return post.get("author") or post.get("source")


def _counts(post):
    title = post.get("title") or ""
    trip = title.replace("景點", "") if _NAMED_RE.match(title) else title
    return not (post.get("sponsored") or post.get("roundup") or _PROMO_RE.search(title) or _CLOSED_RE.search(title) or _TRIP_RE.search(trip) or _LIST_RE.search(title)
                or _DISLIKED_RE.search(_LIKED_RE.sub("", title)))


def _guide_to(post, words, branch=""):
    """因為標題有「攻略」「清單」被當成合輯，其實開頭就寫明只講這家店（「【台東美食】東河包子｜…全攻略」）。"""
    title = _plain(post.get("title"))
    words = [[p for p in re.split("[【】｜|「」》]", w) if p][-1] for w in words if w in title]  # 對照寫「【台東美食】東河包子」的，比括號後面的店名
    return bool(post.get("roundup") and _counts({**post, "roundup": None}) and not _MANY_RE.search(title)
                and branch in title and any(re.match(re.escape(w) + "(?!、)", part.strip()) for part in re.split("[【】｜|「」》]", title) for w in words))


def _branch(name):
    """店名寫了分店的（「大江戶町鰻屋 台南三井店」→「三井」），標題也要寫到那家分店。"""
    found = re.search(r" (?:台北|新北|桃園|新竹|台中|台南|高雄|嘉義|宜蘭|花蓮|屏東|台東|澎湖|金門|馬祖)?(\S{2})\S*(?<!專賣)(?<!小吃)(?<!串烤)店$", _plain(name))
    return found[1] if found else ""


def _starts(title):
    """標題裡可能是店名開頭的片段（括號內多半是地區與宣傳詞，不看）。"""
    for segment in _SPLIT_RE.split(_BRACKET_RE.sub("|", unicodedata.normalize("NFKC", title or ""))):
        words = segment.split()
        for i in range(len(words)):
            yield " ".join(words[i:])


def common_name(posts):
    """不同作者的標題都寫到的店名；找不到回 None。"""
    best = ""
    for post in posts:
        others = [_plain(p.get("title")) for p in posts if author(p) != author(post)]
        for text in _starts(post.get("title")):
            words = [m.span() for m in _NOT_NAME_RE.finditer(text.replace("臺", "台"))]
            for end in range(min(len(text), 16), 2, -1):
                if any(a < end < b for a, b in words):  # 不切在字眼中間，否則「春水堂台中店」會剩下「春水堂台」
                    continue
                name = text[:end].strip()
                if len(name) <= max(2, len(best)) or name.isdigit():  # 「2026 年最…」
                    break
                if not any(_plain(name) in other for other in others):
                    continue
                if _PLACE_END_RE.search(name):  # 不往前縮，否則「士林夜市」會剩下「士林夜」
                    break
                if not _NOT_NAME_RE.search(_plain(name)) and not matching.is_generic(matching.fold(name)):
                    best = name
                    break
    return best or None


def _meal(entry):
    cuisine = set((entry["shop"] or {}).get("cuisine", ()))
    if entry["listed"].get("kind"):  # 人工核對過賣什麼，不看地圖的菜系與店名（地圖把景觀餐廳標成咖啡；華玉冰菓店賣麵）
        return True
    if cuisine and cuisine <= _NOT_MEAL or _NOT_MEAL_RE.search(entry["name"]):
        return False
    sweet = sum(bool(_NOT_MEAL_RE.search(p.get("title") or "")) for p in entry["posts"])
    return bool(cuisine or entry["listed"] or not entry["posts"]) or sweet * 2 < len(entry["posts"])


def _award(entry):
    return ((entry["shop"] or {}).get("michelin") or {}).get("award")


def _entry(name, shop=None, posts=(), listed=None):
    return {"name": name, "shop": shop, "posts": [p for p in posts if _counts(p)], "listed": listed or {}}


def _shop_name(shop):
    branch = shop.get("branch")
    return f"{shop['name']}（{branch}）" if branch and branch not in shop["name"] else shop["name"]


def _candidates(district, shops, posts, listed):
    """這一區所有有依據的店：地圖上的店、人工核對過的店名、同一門牌兩位作者都寫到的店。"""
    def on_shop(shop):
        return entries.setdefault(shop["id"], _entry(_shop_name(shop), shop, shop.get("articles", []) + shop.get("ptt_posts", [])))

    entries = {}
    for shop in shops:
        if shop.get("michelin") or shop.get("articles") or shop.get("ptt_posts"):
            on_shop(shop)
    by_id = {s["id"]: s for s in shops}
    loose = [p for p in posts if not p.get("restaurant_id") and _counts(p)]
    guides = {i["name"]: [p for p in posts if _guide_to(p, [_plain(w) for w in i.get("match", [i["name"]])], _branch(i["name"]))] for i in listed}
    about = Counter(p["url"] for found in guides.values() for p in found)
    for item in listed:
        words = [_plain(w) for w in item.get("match", [item["name"]])]
        if item.get("closed"):  # 已搬走、歇業，或不是吃飯的店：食記留著不推薦，也不讓同門牌規則再認出來
            loose = [p for p in loose if not any(w in _plain(p.get("title")) for w in words)]
            entries.pop(item.get("id"), None)
            continue
        shop = by_id.get(item.get("id"))
        if not shop and ("id" not in item or item["id"]):  # 地圖後來才收錄的店，店名對得上就接過去，免得同一家列兩次
            same = [s for s in shops if any(matching.fold(s["name"]).startswith(matching.fold(w)[:len(matching.fold(s["name"]))])
                                            and len(matching.fold(s["name"])) >= 3 for w in words)]
            shop = same[0] if len(same) == 1 else None
        entry = on_shop(shop) if shop else entries.setdefault(item["name"], _entry(item["name"]))
        entry["name"], entry["listed"] = item["name"], item
        mine = [p for p in loose if any(w in _plain(p.get("title")) and not matching.only_compared(w, _plain(p["title"]))
                                        for w in words)]
        entry["posts"] += mine + [p for p in guides.get(item["name"], ()) if about[p["url"]] == 1]  # 一篇寫到兩家對照過的店就不算
        loose = [p for p in loose if p not in mine]
    at = {}
    for post in loose:
        key = addresses.street_key(post.get("address"))
        if key and post.get("district") == district:
            at.setdefault(key, []).append(post)
    on_map = {}
    for shop in shops:
        on_map.setdefault(addresses.street_key(shop.get("address")), []).append(shop)
    for key, group in at.items():
        name = common_name(group)
        if not name:
            continue
        mine = [p for p in group if _plain(name) in _plain(p.get("title"))]
        same = [s for s in on_map.get(key, ()) if matching.fold(s["name"])[:2] == matching.fold(name)[:2]]
        if len(same) != 1:  # 門牌差幾號、店名一樣：地圖或食記其中一邊寫得不準
            same = [s for s in shops if matching.fold(s["name"]) == matching.fold(name)]
        if len(same) == 1:  # 「查記麵館」就是地圖上同一門牌的「查記牛肉麵」
            on_shop(same[0])["posts"] += mine
        else:
            entries[f"{key}|{name}"] = _entry(name, posts=mine)
    return entries.values()


def _rank(entry):
    authors = len({author(p) for p in entry["posts"]})
    award = _award(entry)
    shop = entry["shop"] or {}
    latest = max((p.get("date") or "" for p in entry["posts"]), default="")
    return (AWARD_SCORE.get(award, 0) + AUTHOR_SCORE[min(authors, 3)],
            not (award or "").startswith("star"),  # 同分時平價的先
            latest,
            0 if shop.get("at") else sum(bool(shop.get(k)) for k in ("price", "opening_hours", "phone", "address")), entry["name"])


def address_of(entry):
    """最近一篇寫了地址的食記寫的地址。"""
    posts = sorted(entry["posts"], key=lambda p: p.get("date") or "", reverse=True)
    return next((p["address"] for p in posts if p.get("address")), None)


def _output(entry):
    shop, listed = entry["shop"] or {}, entry["listed"]
    first = {}
    for post in sorted(entry["posts"], key=lambda p: p.get("date") or "", reverse=True):
        first.setdefault(author(post), post)
    posts = list(first.values())
    # 地圖有菜系就由網站顯示，沒有才由店名推定
    kind = listed.get("kind") or ("" if shop.get("cuisine") else "、".join(tidy.guess_cuisine(entry["name"], None)[0]))
    out = {"name": entry["name"], "id": shop.get("id"), "kind": kind, "authors": len(first),
           "posts": [p["url"] for p in posts[:MAX_POSTS]], "note": listed.get("note")}
    if listed.get("address") or not addresses.street_key(shop.get("address")):  # 有的地圖資料只寫「161號」
        out["address"] = listed.get("address") or address_of(entry)
    if not shop.get("price"):
        out["price"] = next((p["price"] for p in posts if p.get("price")), None)
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _usable(district, shops, posts, listed):
    return [e for e in _candidates(district, shops, posts, listed)
            if not (e["shop"] or {}).get("chain") and not e["listed"].get("chain") and not ((e["shop"] or {}).get("info") or {}).get("status")
            and (e["posts"] or _award(e)) and _meal(e)]


def pick(district, shops, posts, listed=(), limit=PER_DISTRICT):
    """一個行政區的推薦，依序排好。shops、posts 是網站資料檔的格式。"""
    ranked = sorted(_usable(district, shops, posts, listed), key=_rank, reverse=True)
    later = [e for e in ranked if not e["posts"]][UNWRITTEN_FIRST:]
    well_known = [e for e in ranked if _rank(e)[0] >= AUTHOR_SCORE[2] and e not in later]
    chosen, starred, unwritten, brands = [], 0, 0, set()
    for entry in well_known + later + [e for e in ranked if e not in later and e not in well_known]:
        star = (_award(entry) or "").startswith("star")
        brand = matching.fold(matching.split_branch((entry["shop"] or entry)["name"])[0])
        if (star and starred >= MAX_STARRED or not entry["posts"] and unwritten >= MAX_UNWRITTEN
                or brand in brands or len(chosen) >= limit):
            continue
        starred += star
        unwritten += not entry["posts"]
        brands.add(brand)
        chosen.append(_output(entry))
    return chosen


def _areas(payload, cities):
    """逐區給 (市, 行政區, 這一區的店, 這一區的食記)。"""
    areas = {city: payload["meta"]["cities"][city] for city in cities if city in payload["meta"]["cities"]}
    shops = {d: [] for districts in areas.values() for d in districts}
    same_name = Counter(shop["name"] for shop in payload["restaurants"] if not shop.get("at"))  # 由食記補上的店不影響連鎖的判斷
    tagged = Counter(shop["name"] for shop in payload["restaurants"] if shop.get("chain"))
    for shop in payload["restaurants"]:
        if shop.get("district") in shops:
            if shop.get("at"):
                pass
            elif shop.get("chain") and shop.get("michelin") and same_name[shop["name"]] == 1:
                shop = {**shop, "chain": False}  # 地圖有品牌標籤、但全台只有這一家（甲仙的仙香飲食店）
            elif tagged[shop["name"]] >= 3 and tagged[shop["name"]] * 2 > same_name[shop["name"]]:
                shop = {**shop, "chain": True}  # 同名的店多半有品牌標籤，只有這一家漏標（頭份的 NU PASTA）
            shops[shop["district"]].append(shop)
    for city, districts in areas.items():
        for district in districts:
            # 標題沒寫區的（「台北煲仔飯 賀加小吃店」）也給人工核對過的店名比對
            posts = [p for p in payload["latest_posts"] if p.get("district") == district
                     or not p.get("district") and p.get("city") == city]
            yield city, district, shops[district], posts


def candidates(payload, listed, cities=CITIES):
    """逐區給 (行政區, 可以推薦的店)，包含還沒排進前幾名的。"""
    for _city, district, shops, posts in _areas(payload, cities):
        yield district, _usable(district, shops, posts, listed.get(district, ()))


def build(payload, listed=None, cities=CITIES):
    """回傳 {市: {行政區: [推薦]}}；payload 是要寫給網站的整份資料。"""
    listed = load()["districts"] if listed is None else listed
    result = {}
    for city, district, shops, posts in _areas(payload, cities):
        result.setdefault(city, {})[district] = pick(district, shops, posts, listed.get(district, ()))
    return result
