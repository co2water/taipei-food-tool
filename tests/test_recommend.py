"""各區推薦：依據、名額、食記對店家、輸出欄位。全部離線。"""
import unittest
from unittest import mock

from pipeline import locate, prices, recommend
from pipeline.cities import ALL_DISTRICTS, CITIES, city_of
from taipei_food_mcp import core

D = "大安區"


def post(n, title, author=None, **extra):
    return {"title": title, "url": f"https://a.example/{n}", "date": f"2026-11-{n % 28 + 1:02d}",
            "source": author or f"部落格{n}", "district": D, **extra}


def shop(n, name, posts=(), award=None, **extra):
    out = {"id": f"node-{n}", "name": name, "district": D, "address": f"台北市大安區測試路{n}號", "cuisine": ["台式"],
           "articles": list(posts), **extra}
    if award:
        out["michelin"] = {"award": award, "year": 2026}
    return out


def names(shops=(), posts=(), listed=(), **kw):
    return [x["name"] for x in recommend.pick(D, list(shops), list(posts), listed, **kw)]


class TestPick(unittest.TestCase):
    def test_order_by_award_and_authors(self):
        shops = [shop(1, "甲小館", [post(1, "甲小館")]),
                 shop(2, "乙小館", [post(2, "乙小館"), post(3, "乙小館")]),
                 shop(3, "丙小館", [post(4, "丙小館")], award="bib"),
                 shop(4, "丁小館")]  # 沒有依據
        self.assertEqual(names(shops), ["丙小館", "乙小館", "甲小館"])

    def test_same_author_counts_once(self):
        shops = [shop(1, "甲小館", [post(1, "甲小館", "同一人"), post(2, "甲小館", "同一人")]),
                 shop(2, "乙小館", [post(3, "乙小館"), post(4, "乙小館")])]
        picked = recommend.pick(D, shops, [])
        self.assertEqual([(x["name"], x["authors"]) for x in picked], [("乙小館", 2), ("甲小館", 1)])

    def test_left_out(self):
        written = lambda n, title="好吃", **kw: [post(n, title, **kw)]
        shops = [shop(1, "連鎖鍋", written(1), chain=True), shop(2, "歇業館", written(2), info={"status": "已歇業"}),
                 shop(3, "某某咖啡", written(3)), shop(4, "甜甜屋", written(4), cuisine=["甜點"]),
                 shop(5, "業配館", written(5, sponsored=True)), shop(6, "合輯館", written(6, roundup=True)),
                 shop(7, "雷店館", written(7, "雷店館 踩雷了")), shop(9, "收掉館", written(9, "收掉館 好吃(已歇業)")), shop(8, "好好館", written(8))]
        self.assertEqual(names(shops), ["好好館"])

    def test_praise_is_not_complaint(self):
        shops = [shop(1, "甲小館", [post(1, "甲小館 不踩雷")]), shop(2, "乙小館", [post(2, "乙小館 從沒讓人失望")]),
                 shop(3, "丙小館", [post(3, "丙小館 令人失望")])]
        self.assertEqual(sorted(names(shops)), ["乙小館", "甲小館"])

    def test_complaint_wording(self):
        bad = ["最雷的慶生體驗", "超級雷", "有夠雷", "太雷了"]
        good = ["超雷射切割招牌", "好雷同的兩家", "薩爾瓦多 雷夢"]
        for n, words in enumerate(bad + good):
            with self.subTest(words):
                self.assertEqual(bool(names([shop(1, "甲小館", [post(n, f"甲小館 {words}")])])), words in good)

    def test_meal_wording(self):
        shops = [shop(1, "越南法國麵包", [post(1, "越南法國麵包")]), shop(2, "巷口麵包", [post(2, "巷口麵包")]), shop(3, "烤玉米", [post(3, "烤玉米")])]
        self.assertEqual(names(shops), ["越南法國麵包"])

    def test_award_only_after_two_authors(self):
        shops = [shop(n, f"指南{n}館", award="bib") for n in range(1, 5)] + [shop(5, "熱門館", [post(1, "x"), post(2, "x")])]
        self.assertEqual(names(shops)[2], "熱門館")

    def test_limits(self):
        stars = [shop(n, f"星{n}號館", [post(n, "x")], award="star1") for n in range(1, 6)]
        self.assertEqual(len(names(stars)), recommend.MAX_STARRED)
        guide = [shop(n, f"指南{n}館", award="bib") for n in range(1, 8)]
        self.assertEqual(len(names(guide)), recommend.MAX_UNWRITTEN)
        many = [shop(n, f"多家{n}館", [post(n, "x")]) for n in range(1, 15)]
        self.assertEqual(len(names(many)), 10)

    def test_one_branch_per_brand(self):
        shops = [shop(1, "甲小館", [post(1, "x")], branch="南店"), shop(2, "甲小館", [post(2, "x")], branch="北店")]
        self.assertEqual(len(names(shops)), 1)


class TestPostsWithoutShop(unittest.TestCase):
    AT = {"address": "台北市大安區瑞安街9號"}

    def test_two_authors_same_door(self):
        posts = [post(1, "【大安美食】阿水食堂｜隱藏巷弄的好味道", **self.AT), post(2, "阿水食堂 必點三道菜", **self.AT)]
        picked = recommend.pick(D, [], posts)
        self.assertEqual([(x["name"], x["authors"], x["address"]) for x in picked], [("阿水食堂", 2, self.AT["address"])])
        self.assertNotIn("id", picked[0])
        self.assertEqual(names(posts=posts[:1]), [])  # 只有一位作者，店名沒人核對過就不列
        other = [posts[0], post(3, "完全另一家 春風小吃", **self.AT)]  # 同一棟樓的兩家店
        self.assertEqual(names(posts=other), [])

    def test_generic_words_are_not_names(self):
        for word in ("牛肉麵", "大安區美食", "捷運大安站"):
            posts = [post(1, f"{word}｜甲甲甲", **self.AT), post(2, f"{word}｜乙乙乙", **self.AT)]
            self.assertEqual(names(posts=posts), [], word)

    def test_places_are_not_names(self):
        for place in ("士林夜市", "公館水源市場", "JR東日本大飯店", "大立A館", "頭份旗艦店", "朝天宮旁"):
            posts = [post(1, f"{place}｜阿嬤蚵仔煎", **self.AT), post(2, f"{place}｜小李滷味", **self.AT)]
            self.assertEqual(names(posts=posts), [], place)

    def test_preorders_and_snacks_are_not_meals(self):
        for title in ("全國麗園｜2027年菜預購", "億兆食品｜肉鬆沙琪瑪", "粳粽林｜古早味粳粽冰", "魔獸無菸撞球運動館"):
            self.assertEqual(names(posts=[post(1, title, **self.AT), post(2, title, **self.AT)]), [], title)
        self.assertEqual(names(posts=[post(1, "全國麗園｜桌菜", **self.AT), post(2, "全國麗園 台菜", **self.AT)]), ["全國麗園"])

    def test_joins_shop_on_map(self):
        posts = [post(1, "小品雅廚｜江浙菜", **self.AT), post(2, "小品雅廚 必點", **self.AT)]
        picked = recommend.pick(D, [shop(1, "小品雅廚", award="selected")], posts)  # 門牌不同、店名相同
        self.assertEqual([(x["id"], x["authors"]) for x in picked], [("node-1", 2)])
        same_door = shop(2, "小品餐廳", address=self.AT["address"])  # 地圖上還沒有任何食記
        self.assertEqual([x.get("id") for x in recommend.pick(D, [same_door], posts)], ["node-2"])
        self.assertEqual(names([{**same_door, "chain": True}], posts), [])
        picked = recommend.pick(D, [shop(3, "賀加小吃")], [post(3, "賀加小吃店 煲仔飯")], [{"name": "賀加小吃店"}])
        self.assertEqual([x.get("id") for x in picked], ["node-3"])

    def test_listed_address_wins(self):
        listed = [{"name": "搬家館", "id": "node-1", "address": "台北市大安區新路2號"}]
        self.assertEqual(recommend.pick(D, [shop(1, "搬家館", [post(1, "搬家館")])], [], listed)[0]["address"], "台北市大安區新路2號")

    def test_listed_name(self):
        listed = [{"name": "阿水食堂", "match": ["阿水"], "kind": "家常菜", "note": "請先確認。"}]
        picked = recommend.pick(D, [], [post(1, "大安 阿水好吃")], listed)
        self.assertEqual((picked[0]["name"], picked[0]["kind"], picked[0]["note"]), ("阿水食堂", "家常菜", "請先確認。"))
        self.assertEqual(names(listed=listed), [])  # 食記過期後自動退出

    def test_null_id_stays_off_the_map(self):
        shops, posts = [shop(1, "燒肉風間")], [post(1, "燒肉風間老虎城店")]
        listed = {"name": "燒肉風間 老虎城店", "match": ["燒肉風間老虎城"]}
        self.assertEqual(recommend.pick(D, shops, posts, [listed])[0]["id"], "node-1")
        self.assertNotIn("id", recommend.pick(D, shops, posts, [{**listed, "id": None}])[0])  # 地圖上是別的分店

    def test_malls_and_temples_are_not_names(self):
        for a, b in (("LaLaport台中店美食，天堂自助", "台中LaLaport 高木食堂"), ("新竹城隍廟阿水鴨肉", "新竹城隍廟小吃攻略"),
                     ("春香飯店 漢神洲際店", "金磚館 漢神洲際店"),
                     ("2026 年最具話題的年輕人一條街", "檀島香港餐廳大江店 2026 菜單")):
            group = [post(1, a), post(2, b)]
            self.assertIsNone(recommend.common_name(group), (a, recommend.common_name(group)))

    def test_name_is_not_cut_inside_a_word(self):
        for a, b, name in (("春水堂台中店 珍奶", "台中｜春水堂台中店", "春水堂"), ("饗厚牛排桃園店 自助吧", "饗厚牛排桃園店", "饗厚牛排"),
                           ("LaLaport台中店 高木食堂", "LaLaport台中店 天堂自助", None), ("全年免費停車 甲店", "全年免費停車 乙店", None),
                           ("海安路 甲燒肉", "海安路 乙火鍋", None), ("高雄夢時代 甲鰻魚", "高雄夢時代 乙台菜", None),
                           ("台南三井 甲鰻屋", "台南三井 乙韓食", None), ("新樂街 甲麵", "新樂街 乙咖哩", None),
                           ("南紡夢時代 甲", "南紡夢時代 乙", None), ("林口三井 甲", "林口三井 乙", None), ("左營巨蛋 甲燒肉", "左營巨蛋 乙火鍋", None),
                           ("三井OUTLET 甲鰻屋", "三井OUTLET 乙韓食", None), ("新光三越左營店 甲拉麵", "新光三越左營店 乙壽司", None),
                           ("甲燒肉台南店 自助吧", "甲燒肉台南店", "甲燒肉"), ("甲燒肉高雄店 自助吧", "甲燒肉高雄店", "甲燒肉")):
            self.assertEqual(recommend.common_name([post(1, a), post(2, b)]), name)

    def test_single_awarded_shop_with_brand_tag_is_not_a_chain(self):
        def run(*shops):
            payload = {"meta": {"cities": {"台北市": [D]}}, "restaurants": list(shops), "latest_posts": []}
            return [e["name"] for e in recommend.build(payload, {})["台北市"].get(D, [])]
        one, two = dict(shop(1, "仙香飲食店", award="selected"), chain=True), dict(shop(2, "仙香飲食店"), chain=True)
        self.assertEqual(run(one), ["仙香飲食店"])
        self.assertEqual(run(one, two), [])
        self.assertEqual(run(two), [])

    def test_closed_shop_keeps_its_posts(self):
        posts = [post(1, "新村牧場燒肉 開幕", address="台北市大安區甲路1號"), post(2, "新村牧場燒肉 菜單", address="台北市大安區甲路1號")]
        self.assertEqual(names(posts=posts), ["新村牧場燒肉"])
        self.assertEqual(names(posts=posts, listed=[{"name": "新村牧場燒肉", "closed": True}]), [])
        on_map = [shop(1, "花間集", [post(1, "花間集｜義式料理")])]  # 地圖上的店也一樣
        self.assertEqual(names(on_map), ["花間集"])
        self.assertEqual(names(on_map, listed=[{"name": "花間集", "id": "node-1", "closed": True}]), [])

    def test_listed_kind_overrides_map_cuisine(self):
        cafe = dict(shop(1, "瑪莎園", [post(1, "瑪莎園景觀餐廳")]), cuisine=["咖啡"])
        self.assertEqual(names(shops=[cafe]), [])
        self.assertEqual(names(shops=[cafe], listed=[{"name": "瑪莎園", "id": "node-1", "kind": "景觀餐廳"}]), ["瑪莎園"])
        noodles = [post(1, "華玉冰菓店 在地麵店")]
        self.assertEqual(names(posts=noodles, listed=[{"name": "華玉冰菓店"}]), [])
        self.assertEqual(names(posts=noodles, listed=[{"name": "華玉冰菓店", "kind": "麵食"}]), ["華玉冰菓店"])

    def test_snacks_are_not_meals(self):
        self.assertEqual(names(posts=[post(1, "萬味福利社")], listed=[{"name": "萬味福利社"}]), ["萬味福利社"])  # 黑輪店
        for name in ("大麗士可麗餅", "阿坤黑粉圓", "啃蛋黃酥", "宏亞食品職工福利社", "阿涓白糖粿蕃薯椪", "泉捌月 金木犀專賣", "萬里香白糖粿", "阿涓蕃薯椪", "八寶彬圓仔惠",
                     "豐春冰菓店", "北門綠豆沙牛乳大王", "正記黃家綠豆蒜", "韓老爹誠信麻花捲", "源記粉粿冰", "祥賀芒果牛奶冰", "明豐珍兔仔寮牛舌餅", "江記永安喜餅", "連珍糕餅店", "協和冰棒", "古早味剉冰", "祥賀芒果冰", "沈家泡泡冰", "七彩冰果室", "逼逼堂碳烤甜甜圈", "木商珈琲", "葉子抹茶", "高興紅豆湯"):
            self.assertEqual(names(posts=[post(1, name), post(2, name)], listed=[{"name": name}]), [], name)

    def test_wedding_venue_is_not_a_review(self):
        posts = [post(1, "香草莊園森林餐廳 菜單", address="台北市大安區甲路1號"), post(2, "婚宴場地推薦 香草莊園森林餐廳", address="台北市大安區甲路1號")]
        self.assertEqual(names(posts=posts), [])
        self.assertEqual(names(posts=[posts[0], dict(posts[1], title="香草莊園森林餐廳 晚餐")]), ["香草莊園森林餐廳"])

    def test_article_about_several_shops_is_not_a_review(self):
        shops = [shop(1, "甲小館")]
        for title, authors in (("精選四家必吃《甲小館｜乙小館》", 0), ("老街三大美食｜甲小館、乙小館", 0), ("甲小館 菜單、停車、周邊景點", 1), ("宜蘭景點【甲小館】菜單", 1), ("【甲小館】某某洞景點熱門熱炒店", 1), ("景點推薦 甲小館", 0),
                               ("甲小館園區 鳶尾花季起跑！賞花、美食", 0), ("甲小館 櫻花季限定套餐", 1),
                               ("甲小館》南投埔里景點推薦", 1), ("甲小館 獨家訂房代碼現折500元", 0)):
            picked = recommend.pick(D, [dict(shops[0], articles=[post(1, title)])], [])
            self.assertEqual(sum(x["authors"] for x in picked), authors, title)

    def test_guide_to_one_shop_counts(self):
        """標題有「攻略」「清單」被當成合輯，但開頭就寫明是這家店：人工對照過的店才算。"""
        listed = [{"name": "甲乙包子"}, {"name": "丙丁鰻屋 三井店", "match": ["丙丁鰻屋"]}]
        for title, expected in (("【美食】甲乙包子｜70年老字號，菜單停車全攻略", ["甲乙包子"]), ("【甲乙包子】手工包子攻略", ["甲乙包子"]),
                                ("老街必吃清單 有甲乙包子", []), ("甲乙包子 懶人包", []), ("【必吃10家】甲乙包子｜攻略", []), ("甲乙包子vs戊己包子 攻略", []),
                                ("【丙丁鰻屋】101 攻略", []), ("甲乙包子、戊己粥 美食攻略", []), ("必吃清單「甲乙包子」「三井丙丁」「丙丁鰻屋」", []), ("【甲乙包子】2027 年菜清單", []), ("三井餐廳【丙丁鰻屋】攻略", ["丙丁鰻屋 三井店"])):
            self.assertEqual(names(posts=[post(1, title, roundup=True)], listed=listed), expected, title)
            self.assertEqual(names(posts=[post(1, title, roundup=True, sponsored=True)], listed=listed), [], title)
        self.assertEqual(names(posts=[post(1, "【美食】甲乙包子｜攻略", roundup=True)], listed=[{"name": "甲乙包子", "match": ["【美食】甲乙包子"]}]), ["甲乙包子"])
        self.assertEqual(names(posts=[post(1, "【甲乙包子】攻略", roundup=True)]), [])
        for name, branch in (("丙丁鰻屋 台南三井店", "三井"), ("甲乙 大巨蛋店", "大巨"), ("甲乙 烤鴨專賣店", ""), ("甲乙 越南小吃店", ""), ("甲乙包子店", "")):
            self.assertEqual(recommend._branch(name), branch, name)

    def test_county_name_is_not_a_shop_name(self):
        for place in ("宜蘭員山", "花蓮吉安", "屏東潮州", "基隆七堵", "苗栗頭份", "彰化鹿港", "南投埔里", "雲林北港", "嘉義民雄", "台東池上"):
            posts = [post(1, f"{place} 甲家", address="台北市大安區甲路1號"), post(2, f"乙記 {place}", address="台北市大安區甲路1號")]
            self.assertEqual(names(posts=posts), [], place)

    def test_listed_name_joins_shop(self):
        shops = [shop(1, "查記牛肉麵", [post(1, "查記")])]
        picked = recommend.pick(D, shops, [post(2, "查記麵館 紅燒")], [{"name": "查記麵館", "id": "node-1"}])
        self.assertEqual([(x["name"], x["id"], x["authors"]) for x in picked], [("查記麵館", "node-1", 2)])


class TestLinking(unittest.TestCase):
    def find(self, title, **kw):
        shops = [{"id": "node-1", "name": "查記牛肉麵", "district": "信義區", "lat": 25.03, "lng": 121.56},
                 {"id": "node-2", "name": "青菜園", "district": "北投區", "lat": 25.17, "lng": 121.54}]
        listed = {"信義區": [{"name": "查記麵館", "id": "node-1"}, {"name": "沒上地圖", "id": "node-9"}],
                  "北投區": [{"name": "青菜園 二店", "match": ["青菜園二店"], "id": None}]}
        return (locate.Locator(shops, listed).find({"title": title, **kw})[0] or {}).get("id")

    def test_listed(self):
        self.assertEqual(self.find("【信義】查記麵館 皮蛋麵", district="信義區"), "node-1")
        self.assertEqual(self.find("查記麵館", scope="taipei"), "node-1")
        self.assertIsNone(self.find("查記麵館", district="大安區"))
        self.assertIsNone(self.find("查記麵館", scope="taichung"))

    def test_adjective_like_name_needs_phone_or_address(self):
        """「深夜食堂」多半是形容，只有電話或門牌相同才算同一家。"""
        shop = {"id": "node-1", "name": "深夜食堂", "district": "大里區", "address": "台中市大里區測試路1號"}
        locator = locate.Locator([shop])
        self.assertIsNone(locator.find({"title": "深夜食堂超厚生魚片 鰭遇", "scope": "taichung"})[0])
        found = locator.find({"title": "深夜食堂 宵夜", "district": "大里區", "address": "台中市大里區測試路1號"})
        self.assertEqual(found[0], shop)

    def test_only_compared(self):
        self.assertEqual(self.find("青菜園 土雞", district="北投區"), "node-2")
        self.assertIsNone(self.find("青菜園二店 土雞", district="北投區"))  # id 是 null：不接到地圖上的同名店
        self.assertIsNone(self.find("網友盛讚「有贏青菜園，三菜一湯」", district="北投區"))

    def test_next_door_is_another_shop(self):
        self.assertIsNone(self.find("素食麵 青菜園旁 早餐", district="北投區"))
        self.assertEqual(self.find("青菜園 市場旁", district="北投區"), "node-2")
        listed = [{"name": "乙麵", "id": "node-1", "chain": True}]
        self.assertEqual(names(shops=[shop(1, "乙麵", [post(1, "乙麵")])], listed=listed), [])  # 人工標記的連鎖店

    def test_raised_price(self):
        self.assertEqual(prices.extract("午餐Buffet｜從690元漲到1200元", "一人 690 元")["amount"], 1200)
        self.assertIsNone(prices.raised("從 5 家漲到 10 家"))


class TestCities(unittest.TestCase):
    def test_untagged_branch_of_a_chain(self):
        """地圖上同名的店有 3 家以上標了品牌，漏標的那家也當成連鎖；只有 2 家、或多數沒標（同名的獨立店）時不算。"""
        for tagged, plain, expected in ((3, 0, []), (2, 0, ["甲麵"]), (3, 5, ["甲麵"])):
            shops = [dict(shop(i, "甲麵"), district="板橋區", chain=True) for i in range(2, 2 + tagged)] + [dict(shop(i, "甲麵"), district="板橋區") for i in range(20, 20 + plain)]
            payload = {"meta": {"cities": {"台北市": [D]}}, "restaurants": shops + [shop(1, "甲麵", [post(1, "甲麵")])], "latest_posts": []}
            self.assertEqual([x["name"] for x in recommend.build(payload, {})["台北市"][D]], expected)

    def test_post_without_district_stays_in_its_city(self):
        posts = [dict(post(1, "[食記] 新北 甲小館"), district=None, city="新北市"), dict(post(2, "乙小館"), district=None, city=None)]
        payload = {"meta": {"cities": {"台北市": [D], "新北市": ["板橋區"]}}, "restaurants": [], "latest_posts": posts}
        listed = {d: [{"name": "甲小館"}, {"name": "乙小館"}] for d in (D, "板橋區")}
        got = recommend.build(payload, listed)
        self.assertEqual(got["台北市"][D], [])
        self.assertEqual([x["name"] for x in got["新北市"]["板橋區"]], ["甲小館"])


class TestListedFile(unittest.TestCase):
    def test_valid(self):
        listed = recommend.load()["districts"]
        covered = {d for d in ALL_DISTRICTS if CITIES[city_of(d)]["name"] in recommend.CITIES}
        self.assertEqual(len(covered), 12 + 29 + 13 + 16 + 29 + 37 + 38 + 12 + 13 + 33 + 7 + 18 + 26 + 13 + 20 + 20 + 16 + 6 + 6 + 4)
        self.assertEqual(covered - set(listed), {"平溪區", "烏來區", "石碇區", "石門區", "香山區", "竹東鎮", "橫山鄉",
                                                 "北埔鄉", "寶山鄉", "尖石鄉", "台中大安區",
                                                 "左鎮區", "楠西區", "南化區", "關廟區", "龍崎區", "官田區", "西港區", "將軍區",
                                                 "北門區", "後壁區", "東山區", "下營區", "柳營區", "大內區", "山上區", "新市區",
                                                 "旗津區", "路竹區", "燕巢區", "梓官區", "彌陀區", "永安區", "湖內區", "林園區",
                                                 "六龜區", "內門區", "杉林區", "甲仙區", "桃源區", "那瑪夏區", "茂林區", "茄萣區",
                                                 "南澳鄉", "富里鄉", "秀林鄉", "萬榮鄉", "卓溪鄉", "麟洛鄉", "九如鄉", "鹽埔鄉",
                                                 "新埤鄉", "崁頂鄉", "南州鄉", "佳冬鄉", "滿州鄉", "瑪家鄉", "泰武鄉",
                                                 "來義鄉", "春日鄉", "獅子鄉",
                                                 "暖暖區", "卓蘭鎮", "西湖鄉", "泰安鄉", "伸港鄉", "線西鄉",
                                                 "埔鹽鄉", "大城鄉", "竹塘鄉", "二水鄉", "溪州鄉",
                                                 "集集鎮", "中寮鄉", "信義鄉",
                                                 "林內鄉", "大埤鄉", "莿桐鄉", "褒忠鄉", "二崙鄉", "崙背鄉", "台西鄉",
                                                 "東勢鄉", "元長鄉", "水林鄉", "布袋鎮", "溪口鄉", "六腳鄉",
                                                 "義竹鄉", "鹿草鄉", "大埔鄉", "關山鎮", "綠島鄉", "海端鄉", "金峰鄉",
                                                 "蘭嶼鄉",
                                                 "白沙鄉", "望安鄉", "七美鄉", "金湖鎮", "金沙鎮", "金寧鄉", "烈嶼鄉", "烏坵鄉", "莒光鄉"})  # 還沒有要核對的店名
        self.assertLessEqual(set(listed), covered)
        for district, items in listed.items():
            self.assertEqual(len({i["name"] for i in items}), len(items), district)
            for item in items:
                self.assertLessEqual(set(item), {"name", "id", "match", "kind", "address", "note", "closed", "chain", "phone"}, item)
                self.assertTrue(all(len(w) >= 2 for w in item.get("match", [item["name"]])), item)


class TestTool(unittest.TestCase):
    def test_recommend(self):
        shops = [shop(1, "甲小館", [post(1, "甲小館")], award="bib")]
        posts = [post(1, "甲小館", restaurant_id="node-1"), post(2, "阿水食堂 一"), post(3, "阿水食堂 二")]
        payload = {"meta": {"cities": {"台北市": [D, "信義區"], "台東縣": ["池上鄉"]}}, "restaurants": shops, "latest_posts": posts}
        payload["recommendations"] = recommend.build(payload, {D: [{"name": "阿水食堂"}]}, cities=("台北市",))
        store = core.Store(source="unused")
        store.index = lambda index=core.Index(payload): index
        out = core.recommend_restaurants(store, "大安")
        rows = out["recommendations"][0]["restaurants"]
        self.assertEqual([(r["rank"], r["name"], r["review_authors"]) for r in rows], [(1, "甲小館", 1), (2, "阿水食堂", 2)])
        self.assertEqual((rows[0]["id"], rows[1]["on_map"], len(rows[1]["reviews"])), ("node-1", False, 2))
        self.assertEqual(len(core.recommend_restaurants(store, "台北市")["recommendations"]), 1)  # 信義區沒有推薦
        with self.assertRaisesRegex(core.FoodError, "只有台北市"):
            core.recommend_restaurants(store, "台東縣")
        # 新北：沒有依據的區列在 no_picks；一次列好幾區時總數有上限
        payload["meta"]["cities"]["新北市"] = ["板橋區", "土城區"]
        payload["latest_posts"] += [dict(post(n, f"第{n}小館"), district="板橋區", city="新北市") for n in range(10, 16)]
        payload["recommendations"] = recommend.build(payload, {"板橋區": [{"name": f"第{n}小館"} for n in range(10, 16)]}, cities=("台北市", "新北市"))
        store.index = lambda index=core.Index(payload): index
        count = lambda out: {r["district"]: len(r["restaurants"]) for r in out["recommendations"]}
        out = core.recommend_restaurants(store, "新北市")
        self.assertEqual((count(out), out["no_picks"]["districts"]), ({"板橋區": 3}, ["土城區"]))
        with mock.patch.object(core, "MAX_PICK_ROWS", 2):
            self.assertEqual(count(core.recommend_restaurants(store, "新北市", limit=10)), {"板橋區": 2})
        out = core.recommend_restaurants(store)  # 沒給地區：只回家數
        self.assertEqual(out["available"], {"台北市": {D: 1}, "新北市": {"板橋區": 6}})
        self.assertEqual(out["no_picks"], ["信義區", "土城區"])
        self.assertNotIn("recommendations", out)
        self.assertIn("沒有涵蓋新北市", core.recommend_restaurants(store, "新北市")["note"])
        self.assertNotIn("沒有涵蓋", core.recommend_restaurants(store, D)["note"])
        self.assertEqual(count(core.recommend_restaurants(store, "板橋區")), {"板橋區": 6})
        self.assertEqual(core.recommend_restaurants(store, "土城區")["recommendations"], [])
        payload["meta"]["cities"]["新竹縣市"] = ["新竹東區", "竹北市"]
        payload["meta"]["official_names"] = {"新竹東區": "新竹市東區", "竹北市": "新竹縣竹北市"}
        payload["recommendations"] = recommend.build(payload, {})
        store.index = lambda index=core.Index(payload): index
        for place, expected in (("新竹市", ["新竹東區"]), ("新竹縣", ["竹北市"]), ("新竹", ["新竹東區", "竹北市"])):
            self.assertEqual(core.recommend_restaurants(store, place)["no_picks"]["districts"], expected, place)
        with self.assertRaisesRegex(core.FoodError, "沒有「東區」"):
            core.recommend_restaurants(store, "東區")
        payload.pop("recommendations")
        store.index = lambda index=core.Index(payload): index
        with self.assertRaises(core.FoodError):
            core.recommend_restaurants(store)


if __name__ == "__main__":
    unittest.main()
