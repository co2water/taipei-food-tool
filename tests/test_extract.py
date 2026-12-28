import unittest

from pipeline import extract


def top(title, body="", source="blog"):
    candidates = extract.extract_candidates(title, body, source=source)
    return candidates[0] if candidates else None


class TestPttTitles(unittest.TestCase):
    def test_district_slash_name_branch(self):
        cand = top("[食記] 南港/島語自助餐廳 台北漢來店", source="ptt")
        self.assertEqual(cand["name"], "島語自助餐廳")
        self.assertEqual(cand["branch"], "台北漢來店")
        self.assertEqual(cand["district"], "南港區")
        self.assertEqual(cand["rule"], "ptt_title")

    def test_bracket_district_short(self):
        cand = top("[食記] 【信義】範例壽司", source="ptt")
        self.assertEqual(cand["name"], "範例壽司")
        self.assertEqual(cand["district"], "信義區")

    def test_name_branch_space(self):
        cand = top("[食記] 範例麻辣火鍋 大安店", source="ptt")
        self.assertEqual(cand["name"], "範例麻辣火鍋")
        self.assertEqual(cand["branch"], "大安店")

    def test_quoted_title(self):
        candidates = extract.extract_candidates("[心得] 「範例拉麵」排隊心得", source="ptt")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["name"], "範例拉麵")
        self.assertEqual(candidates[0]["rule"], "quoted_title")
        self.assertGreaterEqual(candidates[0]["confidence"], 0.85)


class TestRssTitles(unittest.TestCase):
    def test_bracket_prefix_pipe(self):
        cand = top("【台北美食】範例咖啡｜松山區甜點推薦")
        self.assertEqual(cand["name"], "範例咖啡")
        self.assertEqual(cand["district"], "松山區")
        self.assertEqual(cand["rule"], "rss_title")

    def test_name_dash_district(self):
        cand = top("範例牛肉麵-萬華區老店")
        self.assertEqual(cand["name"], "範例牛肉麵")
        self.assertEqual(cand["district"], "萬華區")

    def test_branch_paren_then_descriptor(self):
        cand = top("【松山美食】範例咖啡（松山店）甜點")
        self.assertEqual(cand["name"], "範例咖啡")
        self.assertEqual(cand["branch"], "松山店")


class TestBodyExtraction(unittest.TestCase):
    def test_labeled(self):
        cand = top("週末去吃了一家餐廳", "店名：範例小館\n地址：台北市大安區範例路1號")
        self.assertEqual(cand["name"], "範例小館")
        self.assertEqual(cand["rule"], "labeled")
        self.assertGreaterEqual(cand["confidence"], 0.9)

    def test_address_neighbor(self):
        cand = top("美食分享", "範例食堂位於台北市中山區範例街2號，湯頭濃郁")
        self.assertEqual(cand["name"], "範例食堂")
        self.assertEqual(cand["rule"], "address_neighbor")
        self.assertEqual(cand["district"], "中山區")

    def test_extract_address(self):
        self.assertEqual(
            extract.extract_address("地址：台北市大安區範例路1號，電話 02-0000"),
            "台北市大安區範例路1號",
        )
        self.assertIsNone(extract.extract_address("沒有地址"))


class TestStopwords(unittest.TestCase):
    def test_marketing_only_title(self):
        self.assertEqual(extract.extract_candidates("台北必吃火鍋推薦"), [])

    def test_district_cuisine_only(self):
        self.assertEqual(extract.extract_candidates("[食記] 台北火鍋", source="ptt"), [])
        self.assertEqual(extract.extract_candidates("[請益] 大安區好吃的火鍋", source="ptt"), [])

    def test_sentence_title_not_name(self):
        candidates = extract.extract_candidates(
            "週末去吃了一家餐廳", "店名：範例小館", source="blog")
        self.assertEqual([c["name"] for c in candidates], ["範例小館"])


class TestAttachExtraction(unittest.TestCase):
    def test_existing_name_kept(self):
        items = [{"title": "【台北美食】別的店｜x", "restaurant_name": "既有店名",
                  "source": "blog"}]
        extracted, no_name = extract.attach_extraction(items)
        self.assertEqual(extracted, 0)
        self.assertEqual(no_name, [])
        self.assertEqual(items[0]["restaurant_name"], "既有店名")
        self.assertEqual(items[0]["extraction_rule"], "existing")

    def test_extract_and_fill_fields(self):
        items = [{"title": "[食記] 萬華/範例牛肉麵", "source": "ptt", "summary": "好吃"}]
        extracted, no_name = extract.attach_extraction(items)
        self.assertEqual(extracted, 1)
        self.assertEqual(no_name, [])
        self.assertEqual(items[0]["restaurant_name"], "範例牛肉麵")
        self.assertEqual(items[0]["district"], "萬華區")
        self.assertTrue(items[0]["extraction_candidates"])

    def test_no_name_goes_to_queue_list(self):
        items = [{"title": "台北必吃火鍋推薦", "source": "blog", "summary": "整理"}]
        extracted, no_name = extract.attach_extraction(items)
        self.assertEqual(extracted, 0)
        self.assertEqual(len(no_name), 1)
        self.assertIsNone(items[0]["restaurant_name"])
        self.assertEqual(items[0]["extraction_candidates"], [])

    def test_candidates_sorted_by_confidence(self):
        candidates = extract.extract_candidates(
            "「範例咖啡」下午茶", "店名：範例咖啡", source="blog")
        confidences = [c["confidence"] for c in candidates]
        self.assertEqual(confidences, sorted(confidences, reverse=True))
        self.assertEqual(candidates[0]["rule"], "labeled")


class TestRealPttTitles(unittest.TestCase):
    """2026-12-14 PTT Food 版實測標題格式（修正前台北兩篇皆抽不到）。"""

    def test_taipei_district_space_tokens(self):
        cand = top("[食記] 台北大安 濟南鮮湯包 總店 好吃合菜 老皮嫩豆腐", source="ptt")
        self.assertEqual(cand["name"], "濟南鮮湯包")
        self.assertEqual(cand["branch"], "總店")
        self.assertEqual(cand["district"], "大安區")

    def test_taipei_district_dash(self):
        cand = top("[食記] 台北大安—印渡風情｜師大商圈二十年老字號", source="ptt")
        self.assertEqual(cand["name"], "印渡風情")
        self.assertEqual(cand["district"], "大安區")

    def test_taipei_district_name(self):
        cand = top("[食記] 台北 中山 雞家莊 必比登老台菜三味雞", source="ptt")
        self.assertEqual(cand["name"], "雞家莊")
        self.assertEqual(cand["district"], "中山區")

    def test_foreign_name_tokens(self):
        cand = top("[食記] 台北 Restaurant 12", source="ptt")
        self.assertEqual(cand["name"], "Restaurant 12")

    def test_mall_and_station_segments_skipped(self):
        cand = top("[食記] 台北燒肉。信義新光三越A4-樂軒松阪亭", source="ptt")
        self.assertEqual(cand["name"], "樂軒松阪亭")
        cand = top("[食記] 台北。中山國中站-貓下去民生早午餐", source="ptt")
        self.assertEqual(cand["name"], "貓下去民生早午餐")

    def test_branch_tail_no_space(self):
        cand = top("[食記] 島語大巨蛋店", source="ptt")
        self.assertEqual(cand["name"], "島語")
        self.assertEqual(cand["branch"], "大巨蛋店")


class TestScope(unittest.TestCase):
    def test_taipei(self):
        self.assertEqual(extract.classify_scope("[食記] 台北大安 某店"), "taipei")
        self.assertEqual(extract.classify_scope("[食記] 台北燒肉。某店"), "taipei")
        self.assertEqual(extract.classify_scope("[食記] 新北投 某拉麵"), "taipei")  # 北投區的新北投

    def test_new_taipei(self):
        for title in (
            "[食記] 新北新莊 觀醬手 1980元無菜單料理",
            "[食記] 新北市林口區。布吉園義麵屋",
            "[食記] 新北 富國原汁牛肉麵",
            "[食記] 三重 金島甜不辣 - 喚醒青春的酸甜滋味",
            "[食記] 醉餓漢堡 新北中和 鹹甜海鹽焦糖蘋果漢堡",
            "[食記] 新店區 某店",
        ):
            self.assertEqual(extract.classify_scope(title), "new_taipei", title)

    def test_other_cities(self):
        for title, scope, district in (
            ("[食記] 桃園市中壢區。Pairrrrrr Cafe", "taoyuan", "中壢區"),
            ("[食記] [新竹] 珍記教堂米粉湯 ～台北30年老店", "hsinchu", None),
            ("[食記] [新竹竹北] 十八子小龍包", "hsinchu", "竹北市"),
            ("[食記] 新竹縣新豐鄉。和宮麵食館", "hsinchu", "新豐鄉"),
            ("[食記] 竹北 鮨安 八訪", "hsinchu", "竹北市"),
            ("[食記] 五方蔬菜煎餅 新竹北區 酥脆蔬菜煎餅加蛋", "hsinchu", "新竹北區"),
            ("[食記] 台中 豐原區｜蘿娜印度廚坊", "taichung", "豐原區"),
            ("[食記] 台中大安區 某店", "taichung", "台中大安區"),
            ("【台中北區美食推薦】山東老牌水餃牛肉麵", "taichung", "台中北區"),
            ("[食記] 八寶彬圓仔惠 台南中西 細棉刨冰配八寶料", "tainan", "中西區"),
            ("[食記] 台南市東區。章成麥芽餅", "tainan", "台南東區"),
            ("[食記] 台南永康 金門素食城", "tainan", "永康區"),
            ("[食記] 澎湖.馬公 - 某某海產", "penghu", "馬公市"),
            ("[食記] 金門金湖 某某牛肉麵", "kinmen", "金湖鎮"),
            ("[食記] 小金門 某某餅店", "kinmen", "烈嶼鄉"),
            ("[食記] 馬祖東引 某某豆花", "lienchiang", "東引鄉"),
            ("[食記] 馬祖 南竿 某某食堂", "lienchiang", "南竿鄉"),
            ("[食記] 高雄.鼓山 - 丹丹漢堡", "kaohsiung", "鼓山區"),
            ("[食記] 左營 某某小館", "kaohsiung", "左營區"),
            ("[食記] 高雄縣鳳山市 某某小館", "kaohsiung", "鳳山區"),
            ("[食記] 宜蘭羅東 某某小館", "yilan", "羅東鎮"),
            ("[食記] 宜蘭.礁溪 - 某某小館", "yilan", "礁溪鄉"),
            ("[食記] 宜蘭市 某某小館", "yilan", "宜蘭市"),
            ("[食記] 花蓮縣花蓮市 某某小館", "hualien", "花蓮市"),
            ("[食記] 花蓮市。某某小館", "hualien", "花蓮市"),
            ("【花蓮光復美食】某某小館", "hualien", "光復鄉"),
            ("[食記] 宜蘭大同 某某小館", "yilan", "大同鄉"),
            ("[食記] 大同 某某小館", "taipei", "大同區"),
            ("[食記] 礁溪 某某小館", "yilan", "礁溪鄉"),
        ):
            self.assertEqual(extract.classify_scope(title), scope, title)
            self.assertEqual(top(title, source="ptt")["district"], district, title)

    def test_weaker_signs_of_a_city(self):
        for title, scope in (("【2026台中合菜餐廳推薦】十家必吃", "taichung"), ("[中壢美食]某某小館", "taoyuan"),
                             ("[食記] 桃園。海霸王（城市商旅桃園航空館）", "taoyuan"), ("[食記] 台中太平洋SOGO 某店", "taichung"),
                             ("比台中好吃的花蓮某店", "unknown"), ("[食記] 桃園機場貴賓室", "outside")):
            self.assertEqual(extract.classify_scope(title), scope, title)
        self.assertIsNone(top("[食記] 台中太平洋百貨 某某小館", source="ptt")["district"])
        self.assertEqual(top("[食記] 桃園縣中壢市 某某小館", source="ptt")["district"], "中壢區")

    def test_island_names_elsewhere(self):
        for title, scope in (("[食記] 馬祖麵店 某某分店", "unknown"), ("[食記] 台北大安 馬祖麵館", "taipei"), ("[食記] 金門快炒 某某店", "unknown"), ("[食記] 台北 金門街某某小館", "taipei"),
                             ("[食記] 澎湖活海鮮 某某店", "unknown"), ("【馬祖新村】某某小館", "unknown"), ("[食記] 馬祖 某某小館", "lienchiang"), ("[食記] 金門 某某小館", "kinmen")):
            self.assertEqual(extract.classify_scope(title), scope, title)

    def test_southern_dishes_and_names_elsewhere(self):
        for title, scope in (("【國父紀念館美食】頂鮮台南擔仔麵 大巨蛋店", "unknown"), ("【三重美食】台南林無刺虱目魚", "new_taipei"),
                             ("[食記] 台南虱目魚粥 台北大安 某店", "taipei"), ("[食記] 新加坡冰城 台南麻豆 核仁蛋黃冰", "tainan"),
                             ("【高雄美食】某某小館", "kaohsiung"), ("[食記] 岡山 某某壽司", "unknown"),
                             ("[食記] 永康街 某某小館", "unknown"), ("[食記] 台中西區 某某小館", "taichung")):
            self.assertEqual(extract.classify_scope(title), scope, title)
        for title, scope, district in (
                ("【台南擔仔麵】台北華西街老店", "taipei", None), ("[食記] 台南粿仔 新竹竹北", "hsinchu", "竹北市"),
                ("[食記] 台南土產牛肉火鍋 台中南屯", "taichung", "南屯區"), ("[食記] 台南 將軍牛肉大王", "tainan", None),
                ("[食記] 台南 東山鴨頭", "tainan", None), ("[食記] 高雄 美濃粄條", "kaohsiung", None),
                ("[食記] 高雄美濃 某某小館", "kaohsiung", "美濃區"), ("桃園八德美食｜某某小館", "taoyuan", "八德區")):
            self.assertEqual((extract.classify_scope(title), top(title, source="ptt").get("district")), (scope, district), title)
        self.assertEqual(top("[食記] 台南 中西式早餐 某某", source="ptt").get("district"), None)

    def test_eastern_dishes_and_names_elsewhere(self):
        for title, scope, district in (
                ("[食記] 宜蘭三星蔥油餅 台北大安", "taipei", "大安區"), ("[食記] 花蓮扁食 台北板橋區", "new_taipei", "板橋區"),
                ("[食記] 宜蘭 三星蔥肉餅", "yilan", None), ("[食記] 台北米其林三星 某某小館", "taipei", None),
                ("宜蘭手工蔥油餅 台北中山區 某某", "taipei", "中山區"), ("花蓮臭豆腐 台中東區 某某", "taichung", "台中東區"),
                ("[食記] 花蓮 玉里橋頭臭豆腐 花蓮店", "hualien", None), ("[食記] 宜蘭羅東 某某小館", "yilan", "羅東鎮"),
                ("【台北美食】宜蘭小吃 某某食堂", "taipei", None), ("【台北美食】花蓮扁食｜在地老店", "taipei", None),
                ("【吉祥冰城】 羅東平價綿綿冰推薦", "yilan", None), ("【某某蛋糕礁溪店】超人氣千層", "yilan", None),
                ("【公館美食】羅東肉羹 某某", "unknown", None), ("吉安街早午餐 某某小館", "unknown", None),
                ("[食記] 光復南路 某某小館", "unknown", None), ("[食記] 中和員山路 某某小館", "unknown", None)):
            self.assertEqual((extract.classify_scope(title), (top(title, source="ptt") or {}).get("district")), (scope, district), title) if district else self.assertEqual(extract.classify_scope(title), scope, title)

    def test_same_named_places(self):
        self.assertEqual(top("[食記] 台北大安 某某小館", source="ptt")["district"], "大安區")
        # 東區、北區很多縣市都有；路名不是區名
        self.assertEqual(extract.classify_scope("[食記] 東區 某某小館"), "unknown")
        self.assertIsNone(top("[食記] 台中大雅路 某某小館", source="ptt")["district"])

    def test_ambiguous_short_names_need_more(self):
        # 「新店」單獨出現可能是「新開的店」，不判定
        self.assertEqual(extract.classify_scope("[食記] 新店 某店"), "unknown")
        self.assertEqual(extract.classify_scope("[食記] 台北新店開幕 某店"), "taipei")

    def test_cross_city_needs_clear_district(self):
        # 「台北 永和豆漿」是店名，不是永和區；「台北 永和 某店」才是
        self.assertEqual(extract.classify_scope("[食記] 台北 永和豆漿大王 復興南路早餐"), "taipei")
        self.assertEqual(extract.classify_scope("[食記] 台北 永和 豆漿大王"), "new_taipei")
        self.assertEqual(extract.classify_scope("【台北橋美食】文化北路阿嬤麵線"), "unknown")

    def test_generic_taipei_label_with_new_taipei_place(self):
        title = "【J.S.FOODIES】林口三井必吃下午茶舒芙蕾鬆餅.台北美食推薦"
        self.assertEqual(extract.classify_scope(title), "unknown")
        self.assertEqual(extract.classify_scope("【東門美食】某小館 台北美食"), "taipei")

    def test_xinbei_inside_other_words(self):
        self.assertEqual(extract.classify_scope("某某咖啡 全新北歐風空間"), "unknown")
        self.assertEqual(extract.classify_scope("老店重新北上開幕 某某拉麵"), "unknown")

    def test_district_from_prefix(self):
        cand = top("[食記] 新北板橋 銀杏鍋物", source="ptt")
        self.assertEqual((cand["name"], cand["district"]), ("銀杏鍋物", "板橋區"))

    def test_outside(self):
        for title in (
            "[食記] 曼谷 鐵道旁咖啡店-JACK Rails Slow Bar",
            "[食記] 沖繩 某店",
            "[食記] 國泰航空CX443 TPE台北-HKG香港 A321neo",
        ):
            self.assertEqual(extract.classify_scope(title), "outside", title)

    def test_lodging_and_sights_are_not_food(self):
        for title in ("宜蘭五結住宿推薦｜『FUN輕鬆民宿』房間有溜滑梯，附早餐", "南投旅遊景點｜『水蛙頭步道』日月潭九蛙疊像",
                      "苗栗頭份親子景點｜『頭份滑步車公園』滑步車賽道", "【屏東住宿】枋客文旅︱頂樓絕美夜景"):
            self.assertFalse(extract.is_food_post(title), title)
        for title in ("【2026埔里景點一日遊】TOP30景點推薦，埔里周邊美食&住宿攻略", "【台南景點】美裕草莓園！草莓香腸好好吃",
                      "【某某民宿餐廳】南庄客家菜", "[食記] 台北大安 某某", "公園旁的牛肉麵", "桃園星巴克大溪公園門市"):
            self.assertTrue(extract.is_food_post(title), title)
        for title in ("壽司郎 三重公園店開幕！", "【中山公園站】蚵仔煎老店", "新竹公園 麗池湖畔咖哩", "公園路 某某老店",
                      "【墾丁美食住宿】鴨肉冬粉、綠豆饌", "步道口的黑輪攤"):
            self.assertTrue(extract.is_food_post(title), title)

    def test_keelung_miaoli_nantou_pingtung(self):
        for title, scope in (
            ("[食記] 基隆 廟口鼎邊趖", "keelung"),
            ("[食記] 台北 基隆路 某某麵店", "taipei"),  # 基隆路在台北
            ("【基隆路美食】某某咖哩", "unknown"),
            ("[食記] 信義區 基隆營養三明治", "taipei"),
            ("[食記] 基隆信義 某某海產", "keelung"),
            ("[食記] 台北信義 某某", "taipei"),
            ("[食記] 南投信義 某某", "nantou"),
            ("[食記] 清境 某某", "nantou"),
            ("[食記] 台中 南投意麵", "taichung"),
            ("[食記] 台中 埔里米粉", "taichung"),
            ("[食記] 頭份 某某", "miaoli"),
            ("[食記] 苗栗公館 某某", "miaoli"),
            ("[食記] 公館 某某", "unknown"),  # 台北也有公館
            ("[食記] 內湖 大湖公園站 某某", "taipei"),
            ("[食記] 小琉球 某某燒烤", "pingtung"),
            ("[食記] 屏東東港 某某", "pingtung"),
            ("[食記] 台北 東港鮪魚飯", "taipei"),
            ("[食記] 台北 萬巒豬腳", "taipei"),
            ("[食記] 台北中山 潮州牛肉火鍋", "taipei"),
            ("[食記] 高雄 屏東肉圓", "kaohsiung"),
            ("[食記] 台中 暖暖的火鍋", "taichung"),
            ("永康街 南投滷肉飯", "unknown"),
            ("西門町美食｜屏東燒冷冰", "unknown"),
            ("[食記] 霧臺鄉 某某", "pingtung"),
        ):
            self.assertEqual(extract.classify_scope(title), scope, title)

    def test_changhua_yunlin_chiayi_taitung(self):
        for title, scope in (
            ("[食記] 嘉義市西區。某店", "chiayi"),
            ("[食記] 嘉義.布袋 - 某某海產", "chiayi"),
            ("【員林美食】彰化劉肉圓", "changhua"),
            ("[食記] 台西鄉 某某", "yunlin"),
            ("[食記] 臺西鄉 某某", "yunlin"),
            ("[食記] 臺東 某某", "taitung"),
            ("[食記] 東勢鄉 某某", "yunlin"),
            ("[食記] 東勢區 某某", "taichung"),
            ("[食記] 綠島 某某", "taitung"),
            ("[食記] 奮起湖 某某便當", "chiayi"),
            ("[食記] 台中 嘉義雞肉飯", "taichung"),
            ("[食記] 台北 鹿港麵線糊", "taipei"),
            ("[食記] 高雄 池上飯包", "kaohsiung"),
            ("[食記] 台中東區 某某", "taichung"),
            ("【小滿 嘉義米糕 香菇肉羹】中壢觀光夜市美食", "unknown"),
            ("板橋嘉義街 某某", "unknown"),
            ("[食記] 台南 成功路 某某", "tainan"),
            ("布袋戲主題餐廳", "unknown"),
            ("某某海鮮｜台北港美食推薦", "unknown"),
            ("宜蘭【某某茶屋】田野茶館，眺望龜山島", "yilan"),
            ("【北港美食】阿國肉羹", "yunlin"),
            ("【悟饕池上飯包】忠孝復興便當", "unknown"),
            ("池上便當 忠孝店", "unknown"),
            ("綠島小夜曲 民歌餐廳", "unknown"),
            ("鹿港小鎮｜東區台菜", "unknown"),
            ("員林商店 懷舊餐廳", "unknown"),
            ("奮起湖便當 忠孝店", "unknown"),
            ("西螺醬油拉麵", "unknown"),
            ("[食記] 嘉義米糕 板橋店", "unknown"),
            ("[食記] 彰化肉羹 板橋店", "unknown"),
            ("[食記] 台東東河包子 板橋店", "unknown"),
            ("[食記] 台東 東河包子", "taitung"),
            ("福興街 某某麵店", "unknown"),
        ):
            self.assertEqual(extract.classify_scope(title), scope, title)

    def test_unknown_not_guessed(self):
        self.assertEqual(extract.classify_scope("[食記] 島語大巨蛋店"), "unknown")


if __name__ == "__main__":
    unittest.main()
