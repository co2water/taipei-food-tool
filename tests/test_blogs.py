"""部落格來源：robots 判斷、事實抽取、快取與失敗隔離、配對規則。全部離線。"""
import gzip
import json
import re
import tempfile
import time
import unittest
import unittest.mock
import urllib.error
from datetime import date
from pathlib import Path

from pipeline import addresses, live, locate, matching
from pipeline.collectors import blogs, osm

TODAY = date(2026, 12, 15)
BLOG = {"name": "測試部落格", "host": "blog.example", "type": "wordpress", "sponsored_categories": [9]}


def shop(name, ref, lat=25.03, lng=121.54, district="大安區", **tags):
    r = osm.parse_overpass_response({"elements": [
        {"type": "node", "id": ref, "lat": lat, "lon": lng,
         "tags": {"name": name, "amenity": "restaurant", **tags}}]})[0]
    r["district"] = district
    return r


def wp(title, body="", day="2026-12-01T10:00:00", link="https://blog.example/1", categories=()):
    return {"title": {"rendered": title}, "link": link, "date": day,
            "content": {"rendered": body}, "categories": list(categories)}


class TestRobots(unittest.TestCase):
    URL = "https://blog.example/category/taipei/feed/"

    def test_wildcard_disallow_is_honoured(self):
        self.assertFalse(blogs.robots_allows("User-agent: *\nDisallow: /*/feed/", self.URL))
        self.assertFalse(blogs.robots_allows("User-agent: a\nUser-agent: *\nDisallow: /*/feed/", self.URL))

    def test_other_agents_rules_do_not_apply(self):
        self.assertTrue(blogs.robots_allows("User-agent: BadBot\nDisallow: /*/feed/\n"
                                            "User-agent: *\nDisallow: /wp-admin/", self.URL))
        self.assertTrue(blogs.robots_allows("", self.URL))


class TestAddresses(unittest.TestCase):
    def test_same_door_written_differently(self):
        # 「美村路」的「美村」不是村名
        self.assertEqual(addresses.street_key("403臺中市西區美村路一段203號"), addresses.street_key("美村路1段203號"))
        self.assertEqual(addresses.street_key("臺中市西屯區潮洋里14鄰市政路581之1號"), addresses.street_key("市政路581號"))
        self.assertEqual(addresses.street_key("106臺北市大安區和平東路二段118巷57號"),
                         addresses.street_key("台北市大安區和平東路2段118巷57號1樓"))
        self.assertEqual(addresses.street_key("忠孝東路四段205巷7弄11號"),
                         addresses.street_key("台北市大安區忠孝東路四段205巷7弄11之1號"))
        self.assertNotEqual(addresses.street_key("四維路170巷27號"), addresses.street_key("四維路170號"))
        self.assertIsNone(addresses.street_key("台北市"))

    def test_door_key_without_street(self):
        """鄉下的門牌沒有路名：用聚落、沒寫聚落用村里，「某某巷」也算。"""
        for address, key in (("苗栗縣大湖鄉富興村水尾2-22號", "水尾||||2-22"), ("臺南市白河區關子嶺６５號之２８", "關子嶺||||65-28"), ("關子嶺65-28號", "關子嶺||||65-28"),
                             ("苗栗縣通霄鎮白東里5鄰37號", "白東||||37"), ("苗栗縣通霄鎮白東132號前", "白東||||132"), ("南投縣魚池鄉新城村通文巷6之31號", "通文巷||||6-31"),
                             ("嘉義縣中埔鄉隆興村汴頭1附71號", "汴頭||||1-71"), ("高雄市美濃區吉洋里成功新村27-5號", "成功新村||||27-5"), ("臺南市善化區坐駕里12弄29號", "坐駕|||12|29"),
                             ("花蓮縣花蓮市國興里豐村12號", "豐||||12"), ("豐村12號", "豐||||12")):
            self.assertEqual(addresses.door_key(address), key, address)
            self.assertIsNone(addresses.street_key(address), address)
        for address in ("台南市安定區77之32號", "花蓮縣壽豐鄉台11線鹽寮129號", "彰化縣大村鄉大村路臨12號", "台北市大安區", "", None):
            self.assertIsNone(addresses.door_key(address), address)

    def test_phones(self):
        self.assertEqual(addresses.find_phones("02-2345-6789 / (02)23456789 / +886 2 2345 6789"), ["23456789"])
        self.assertEqual(addresses.find_phones("手機 0912-345-678"), [])
        self.assertEqual(addresses.find_phones("06-222-3344、07 5583777"), ["6-2223344", "7-5583777"])
        self.assertEqual(addresses.find_phones("03-936-1234、(039)361-234、038-333-555、(03)8333555"), ["3-9361234", "3-8333555"])
        self.assertEqual(addresses.find_phones("+886 38 359 819、+886 3 936 1234"), ["3-8359819", "3-9361234"])
        self.assertEqual(addresses.find_phones("037-123456、(037)123-456、049-298-1234、(08)755-1234、08 889 9575"),
                         ["3-7123456", "4-92981234", "8-7551234", "8-8899575"])
        self.assertEqual(addresses.find_phones("0800-123456、0800123456"), [])  # 免付費電話
        self.assertEqual(addresses.find_phones("06-926-9220、(082)311-943、+886 82 321561、0836-22847、+886 836 55545、08-7551234"),
                         ["6-9269220", "8-2311943", "8-2321561", "8-3622847", "8-3655545", "8-7551234"])  # 金門是 082、馬祖是 0836
        self.assertEqual(addresses.find_phones("049-2-981234、+886 49 2422 279"), ["4-92981234", "4-92422279"])
        self.assertEqual(addresses.find_phones("2026-06 100 2025"), [])  # 日期不是電話


class TestGet(unittest.TestCase):
    def test_gzip(self):
        for body, headers in ((gzip.compress("食記".encode()), {"Content-Encoding": "gzip"}), ("食記".encode(), {})):
            response = unittest.mock.MagicMock(headers=headers)
            response.__enter__.return_value = response
            response.read.return_value = body
            with unittest.mock.patch("urllib.request.urlopen", return_value=response):
                self.assertEqual(blogs._get("https://a.example/"), "食記")


class TestRepublished(unittest.TestCase):
    """有的站把舊文改成今年的日期重新上架，不能算近一年的食記。"""

    def test_photo_months(self):
        up = "https://a.example/wp-content/uploads/"
        for url, expected in (
                (up + "2022/05/1.jpg", "2022-05"), (up + "2026/05/PXL_20220710_0355.jpg", "2022-07"), (up + "2026/05/IMG_20260430.jpg", "2026-04"),
                (up + "20260224174156_0_3a4a66.jpg", "2026-02"), (up + "2021/03/IMG_20260430.jpg", "2026-04"),  # 新照片補進舊文章，放在舊文章的資料夾
                (up + "2022/01/1794414465-3a4b.jpg", "2026-11"), (up + "1794414465123.jpg", "2026-11"), (up + "26-340.jpg", None), (up + "1234567890123456.jpg", None),
                ("https://live.staticflickr.com/65535/55696963575_6019a2c83a_b.jpg", "2026-12"),
                ("https://farm66.static.flickr.com/65535/52533846319_139d52b302_b.jpg", "2022-06")):
            self.assertEqual(list(blogs.photo_months(f'<img src="{url}">').values()), [expected] if expected else [], url)
        sizes = "".join(f'<img src="{up}2026/03/a{n}.jpg">' for n in ("", "-300x200", "-scaled"))
        self.assertEqual(len(blogs.photo_months(sizes)), 1)  # 同一張的各種尺寸

    def test_revisited(self):
        for text, expected in (("<b>2026年5月</b>再訪囉", "2026-05"), ("2021年初訪，2026年再訪", "2026"), ("2026/8 二訪", "2026-08"),
                               ("2026再訪", "2026"), ("2026 5月再訪", "2026-05"), ("2026.06.27 再訪更新", "2026-06"), ("2026.05.12(六)再訪", "2026-05"),
                               ("2026年5月&nbsp;再訪", "2026-05"), ("2026年想要再訪", ""), ("2026年期待再訪", ""), ('<a href="/x">2026再訪別家</a>', ""),
                               ("2026年8月更新菜單", ""), ("歡迎再訪", ""), ("2019年開幕，期待再訪", "")):
            self.assertEqual(blogs.revisited(text), [expected] if expected else [], text)

    def test_new_visit(self):
        old = ["2022-05"] * 8
        for months, revisited, expected in (
                (old, "", False), (["2026-03"], "", True), (["2025-08"], "", True), (["2025-07"], "", False), ([], "", False), ([], "2026-05", True), (old, "2024-05", False), (old, "2026", True), (old, "2025", False), (old, "2099", False),
                (old + ["2026-03"] * 2, "", False), (old + ["2026-03"] * 3, "", True), (old * 9 + ["2026-03"] * 5, "", True),
                (old + ["2026-10"] * 9, "", True), (old + ["2026-12"] * 9, "", False)):  # 發布後才有的是側欄縮圖
            check = {"month": "2026-09", "revisited": [revisited] if revisited else [], "photos": dict(enumerate(months))}
            self.assertEqual(blogs.has_new_visit(check, "2025-08"), expected, (months, revisited))

    def test_long_text_is_not_slow(self):
        start = time.time()
        for body in ("好吃" * 50000, '<img src="data:image/png;base64,' + "aB3/" * 50000 + '">', "2026年5月" * 20000):
            blogs.photo_months(body)
            blogs.revisited(body)
        self.assertLess(time.time() - start, 5)

    def test_photos_shared_by_many_posts_do_not_count(self):
        banner = '<img src="https://a.example/uploads/2099/01/banner.jpg">'
        posts = [self.post(f"舊文{n}", n, banner) for n in range(1, 6)]
        self.assertEqual(self.fetch(posts, [500, 490, 480, 400])[0], [])
        self.assertEqual(len(self.fetch(posts[:4], [500, 490, 480, 400])[0]), 4)

    def fetch(self, posts, earlier, today=date(2099, 6, 1)):
        asked = []

        def get(url):
            asked.append(url)
            if url.endswith("robots.txt"):
                return ""
            if "before=" in url:
                return json.dumps([{"id": n} for n in earlier])
            return json.dumps(posts[(int(re.search(r"&page=(\d+)", url)[1]) - 1) * 100:][:100])
        found = blogs.fetch_posts(BLOG, "2098-06-01", get=get, sleep=lambda _s: None, today=today)
        self.assertFalse(any("check" in p for p in found))
        return [p["title"] for p in found], asked

    def post(self, title, number, body=""):
        return {**wp(title, body, "2099-02-01T00:00:00", f"https://blog.example/{number}"), "id": number}

    def test_old_number_without_new_photos_is_left_out(self):
        new_photo = '<img src="https://a.example/uploads/2099/01/1.jpg">'
        old = [self.post(f"舊文{n}", n) for n in range(1, 101)]  # 整頁都是舊文也要繼續翻頁
        titles, asked = self.fetch([*old, self.post("重訪", 150, new_photo), self.post("新文章", 900)], [500, 490, 480, 400, 300])
        self.assertEqual(titles, ["重訪", "新文章"])
        self.assertIn("before=2098-04-02T", asked[-1])  # 一年又兩個月以前

    def test_kept_when_there_is_nothing_to_compare(self):
        self.assertEqual(self.fetch([self.post("某店", 5)], [500, 490])[0], ["某店"])  # 新開的站
        titles, asked = self.fetch([self.post("某店", 5, '<img src="https://a.example/uploads/2099/01/1.jpg">')], [])
        self.assertEqual((titles, len(asked)), (["某店"], 2))  # 都有新照片就不必多問一次

    def test_late_added_post_does_not_raise_the_limit(self):
        self.assertEqual(self.fetch([self.post("某店", 600)], [900, 500, 490, 480])[0], ["某店"])

    def test_short_answer_is_a_failure(self):
        with self.assertRaises(ValueError):
            blogs.fetch_posts(BLOG, "2025-01-01", get=lambda url: "" if url.endswith("robots.txt") else "[]", sleep=lambda _s: None, at_least=1)


class TestDerive(unittest.TestCase):
    def derive(self, title, body="", categories=()):
        return blogs.parse_wordpress(json.dumps([wp(title, body, categories=categories)]), BLOG)[0]

    def test_facts_without_body(self):
        p = self.derive("【東門美食】某某小館 好吃", "<p>秘密內文</p><p>地址：台北市大安區金華街1號</p><p>電話：02-2345-6789</p>")
        self.assertEqual((p["scope"], p["district"], p["phone"]), ("taipei", "大安區", "23456789"))
        self.assertEqual(p["address"], "台北市大安區金華街1號")
        self.assertNotIn("秘密內文", json.dumps(p, ensure_ascii=False))

    def test_outside_and_roundup(self):
        p = self.derive("板橋好店", "地址：新北市板橋區文化路一段1號")
        self.assertEqual((p["scope"], p["district"]), ("new_taipei", "板橋區"))
        self.assertEqual(self.derive("澎湖好店", "地址：澎湖縣馬公市中正路1號")["scope"], "penghu")
        p = self.derive("某店", "地址：404台中市北區學士路1號 電話 (04)2233-4455")
        self.assertEqual((p["scope"], p["district"], p["phone"]), ("taichung", "台中北區", "4-22334455"))
        p = self.derive("某店", "地址：新竹縣竹北市光明六路東一段12號，電話：03-5551234")
        self.assertEqual((p["scope"], p["district"], p["phone"]), ("hsinchu", "竹北市", "3-5551234"))
        p = self.derive("某店", "地址：台南市南區同安里興南街36號，電話：06-296-0764")
        self.assertEqual((p["scope"], p["district"], p["phone"]), ("tainan", "台南南區", "6-2960764"))
        p = self.derive("某店", "地址：813高雄市左營區立文路96號 電話 (07)558-3777")
        self.assertEqual((p["scope"], p["district"], p["phone"]), ("kaohsiung", "左營區", "7-5583777"))
        p = self.derive("某店", "<p>地址：台<span>南市永康區</span>中華路1號</p>")  # 標籤切開市名
        self.assertEqual((p["scope"], p.get("address")), ("tainan", "台南市永康區中華路1號"))
        for text, scope, district, address in (
                ("地址：宜蘭縣羅東鎮中正北路179號", "yilan", "羅東鎮", "宜蘭縣羅東鎮中正北路179號"),
                ("地址：宜蘭市中山路五段130號", "yilan", "宜蘭市", "宜蘭縣宜蘭市中山路五段130號"),  # 省略縣名
                ("地址：260宜蘭縣宜蘭市三清路12號", "yilan", "宜蘭市", "宜蘭縣宜蘭市三清路12號"),
                ("地址：花蓮縣 花蓮市 節約街7號", "hualien", "花蓮市", "花蓮縣花蓮市節約街7號"),
                ("地址：花蓮吉安鄉中央路三段1號", "hualien", "吉安鄉", "花蓮縣吉安鄉中央路三段1號"),
                ("地址：200基隆市信義區信一路1號", "keelung", "基隆信義區", "基隆市信義區信一路1號"),
                ("地址：苗栗頭份市中正二路210號", "miaoli", "頭份市", "苗栗縣頭份市中正二路210號"),
                ("地址：南投縣信義鄉明德村玉山路1號", "nantou", "信義鄉", "南投縣信義鄉明德村玉山路1號"),
                ("地址：屏東縣霧臺鄉中山路1號", "pingtung", "霧台鄉", "屏東縣霧台鄉中山路1號"),
                ("地址：880澎湖縣馬公市民族路88號", "penghu", "馬公市", "澎湖縣馬公市民族路88號"),
                ("地址：馬公市鎖港里鎖管港121-2號", "penghu", "馬公市", "澎湖縣馬公市鎖港里鎖管港121-2號"),  # 離島的門牌多半沒有路名
                ("地址：澎湖縣西嶼鄉外垵村4-8號", "penghu", "西嶼鄉", "澎湖縣西嶼鄉外垵村4-8號"),
                ("地址：金門縣金湖鎮小徑73號", "kinmen", "金湖鎮", "金門縣金湖鎮小徑73號"),
                ("地址：金門縣金城鎮民生路45巷1號", "kinmen", "金城鎮", "金門縣金城鎮民生路45巷1號"),
                ("地址：連江縣北竿塘岐村273之8號", "lienchiang", "北竿鄉", "連江縣北竿鄉塘岐村273之8號"),
                ("地址：台北市信義區基隆路一段1號", "taipei", "信義區", "台北市信義區基隆路一段1號")):
            p = self.derive("某店", text)
            self.assertEqual((p["scope"], p.get("district"), p.get("address")), (scope, district, address), text)
        p = self.derive("【台北近郊】某牧場", "地址：宜蘭縣員山鄉湖北村12鄰99號")  # 沒有路名的門牌
        self.assertEqual((p["scope"], p["district"], p.get("address")), ("yilan", "員山鄉", None))
        self.assertEqual(self.derive("某店", "地址：花蓮縣富里鄉羅山71號")["district"], "富里鄉")
        p = self.derive("[澎湖]某某甕缸雞", "台南市安平區建平十七街3號")  # 內文只寫了別家分店的門牌
        self.assertEqual((p["scope"], p.get("address")), ("penghu", None))
        # 文中另有別市分店的門牌、電話：用和標題相符的那一個
        p = self.derive("【新竹某某窯烤雞】芎林美食推薦", "新竹縣芎林鄉富林路二段556-1號 03-592-1234 南投店 南投縣草屯鎮中正路1號 049-2802217")
        self.assertEqual((p["district"], p["phone"]), ("芎林鄉", "3-5921234"))
        p = self.derive("【台中神岡美食】某某蚵嗲", "台中市神岡區三社路241巷33號，苗栗縣頭份市中正路5號，04-2562-1234")
        self.assertEqual((p["district"], p["phone"]), ("神岡區", "4-25621234"))
        self.assertNotIn("address", self.derive("【台北美食】某某", "台北市大安區金華街1號 新北市板橋區文化路一段1號"))
        self.assertNotIn("phone", self.derive("[食記] 台中 某某", "電話 08-7551234"))
        p = self.derive("[彰化]某某甕缸雞", "台南市安平區建平十七街3號")
        self.assertEqual((p["scope"], p.get("address"), p.get("district")), ("changhua", None, None))
        self.assertEqual(self.derive("[台北]某某", "新北市板橋區文化路一段1號")["district"], "板橋區")
        for body, city, district, phone in (
                ("地址：彰化縣員林市萬年里員水路二段133號 電話：04-8313929", "changhua", "員林市", "4-8313929"),
                ("地址：嘉義市東區林森里忠孝路306號 05-2251234", "chiayi", "嘉義東區", "5-2251234"),
                ("地址：臺東縣臺東市中山路1號 (089)331-234", "taitung", "台東市", "8-9331234"),
                ("地址：臺東市中山里光明路271號 +886 89 331 234", "taitung", "台東市", "8-9331234"),
                ("地址：雲林縣臺西鄉中央路1號 (05)698-1234", "yunlin", "台西鄉", "5-6981234"),
                ("地址：彰化縣芬園鄉彰南路五段1號 049-252-1234", "changhua", "芬園鄉", "4-92521234")):
            p = self.derive("某某麵店", body)
            self.assertEqual((p["scope"], p["district"], p["phone"]), (city, district, phone), body)
        self.assertNotIn("phone", self.derive("[食記] 台中 某某", "電話 04-7234567"))  # 彰化的號碼
        # 附了各分店門牌的單店文章、標題有「攻略」的單店文章，都不是懶人包
        shops = "地址：南投縣竹山鎮集山路二段307號 電話：04 9262 5255 營業時間：平日十點半到晚上八點 其他分店 嘉義縣中埔鄉頂中下街81-5號 台南市安平區建平十七街3號 屏東縣枋山鄉加祿路157之1號"
        p = self.derive("某某甕缸雞竹山店》南投竹山美食", shops)
        self.assertEqual((p["district"], p.get("roundup")), ("竹山鎮", None))
        self.assertTrue(self.derive("某某甕缸雞各店比較", shops)["roundup"])
        p = self.derive("【黃記涼麵】嘉義美食推薦！停車攻略", "嘉義市東區興中街6號")
        self.assertEqual((p["district"], p.get("roundup")), ("嘉義東區", None))
        self.assertTrue(self.derive("鹿港美食攻略", "彰化縣鹿港鎮中山路1號 彰化縣鹿港鎮民權路2號")["roundup"])
        self.assertTrue(self.derive("鹿港美食攻略", "")["roundup"])
        # 市名和區對不上的寫法不當成門牌
        self.assertNotIn("address", self.derive("某店", "地址：台北市板橋區文化路一段1號"))
        p = self.derive("【台北美食】大安區懶人包", "地址：台北市大安區金華街1號")
        self.assertTrue(p["roundup"])
        self.assertNotIn("address", p)

    def test_sponsored_by_text_or_category(self):
        self.assertTrue(self.derive("台北某店", "感謝店家邀請")["sponsored"])
        self.assertTrue(self.derive("台北某店", categories=[9])["sponsored"])
        self.assertTrue(self.derive("台北某店", "店家資訊 *本文為邀約，內容為個人感受")["sponsored"])
        self.assertFalse(self.derive("台北某店", "自費，本文不是邀約")["sponsored"])


class TestFetch(unittest.TestCase):
    def test_robots_refusal_stops_before_fetching_posts(self):
        calls = []

        def get(url):
            calls.append(url)
            return "User-agent: *\nDisallow: /wp-json/"

        with self.assertRaises(blogs.RobotsDisallowed):
            blogs.fetch_posts(BLOG, "2026-01-01", get=get, sleep=lambda _s: None)
        self.assertEqual(len(calls), 1)

    def test_one_broken_post_does_not_lose_the_page(self):
        calls = []

        def get(url):
            if url.endswith("robots.txt"):
                return ""
            size, page = (int(x) for x in re.search(r"per_page=(\d+)&page=(\d+)", url).groups())
            calls.append(size)
            numbers = range((page - 1) * size, min(page * size, 25))
            if not numbers:
                raise urllib.error.HTTPError(url, 400, "past the end", {}, None)
            text = json.dumps([wp(f"某店{n}", "", link=f"https://blog.example/{n}") for n in numbers], ensure_ascii=False)
            return text.replace("某店7", '某"店') if 7 in numbers else text

        posts = blogs.fetch_posts(BLOG, "2025-01-01", get=get, sleep=lambda _s: None)
        self.assertEqual(len(posts), 24)
        self.assertEqual((calls.count(100), calls.count(10), calls.count(1)), (1, 4, 10))

    def test_broken_posts_do_not_stop_paging(self):
        def get(url):
            if url.endswith("robots.txt"):
                return ""
            size, page = (int(x) for x in re.search(r"per_page=(\d+)&page=(\d+)", url).groups())
            numbers = range((page - 1) * size, min(page * size, 250))
            text = json.dumps([wp(f"某店{n}", "", link=f"https://blog.example/{n}") for n in numbers], ensure_ascii=False)
            return text.replace("某店", '某"店', 1) if set(numbers) & set(range(6)) else text

        self.assertEqual(len(blogs.fetch_posts(BLOG, "2025-01-01", get=get, sleep=lambda _s: None)), 244)

    def test_feed_posts_older_than_old_id_need_a_new_visit(self):
        """RSS 沒有文章編號欄位，用 guid 的「?p=」認出改日期的舊文；內文有新照片的留下。"""
        def item(slug, guid, photo):
            return (f"<item><title>{slug}</title><link>https://a.example/{slug}</link><guid>https://a.example/{guid}</guid>"
                    f"<pubDate>Tue, 29 Dec 2026 04:43:20 +0000</pubDate><description>&lt;img src=\"https://a.example/{photo}/1.jpg\"&gt;</description></item>")
        xml = "<rss><channel>" + item("new", "?p=120", "2019/01") + item("old", "?p=90", "2019/01") + item("moved", "moved", "2019/01") \
            + item("again", "?p=80", "2026/11") + "</channel></rss>"
        def run(**extra):
            blog = {"name": "甲", "host": "a.example", "type": "rss", "feed": "https://a.example/feed/", **extra}
            pages = iter(["", xml, "<rss><channel></channel></rss>"])
            found = blogs.fetch_posts(blog, "2025-12-29", get=lambda _url: next(pages), sleep=lambda _s: None, today=date(2026, 12, 29))
            self.assertFalse(any("check" in p for p in found))
            return [p["title"] for p in found]
        self.assertEqual(run(old_id=100), ["new", "again"])
        self.assertEqual(run(), ["new", "old", "moved", "again"])

    def test_blank_page_is_fetched_in_smaller_parts(self):
        def get(url, limit=10):
            if url.endswith("robots.txt"):
                return ""
            size, page = (int(x) for x in re.search(r"per_page=(\d+)&page=(\d+)", url).groups())
            if size > limit:
                return ""
            numbers = range((page - 1) * size, min(page * size, 25))
            if not numbers:
                raise urllib.error.HTTPError(url, 400, "past the end", {}, None)
            return json.dumps([wp(f"某店{n}", "", link=f"https://blog.example/{n}") for n in numbers])

        self.assertEqual(len(blogs.fetch_posts(BLOG, "2025-01-01", get=get, sleep=lambda _s: None)), 25)
        with self.assertRaises(ValueError):  # 小頁也空白：算抓取失敗，不逐篇試
            blogs.fetch_posts(BLOG, "2025-01-01", get=lambda url: get(url, 0), sleep=lambda _s: None)

    def test_crawl_delay_from_robots(self):
        waits = []
        blogs.fetch_posts(BLOG, "2025-01-01", sleep=waits.append,
                          get=lambda url: "User-agent: *\nCrawl-delay: 20" if url.endswith("robots.txt") else "[]")
        self.assertEqual(waits, [20])
        self.assertEqual(blogs.crawl_delay("User-agent: Other\nCrawl-delay: 20"), blogs.DELAY_SECONDS)
        self.assertEqual(blogs.crawl_delay("User-agent: *\nCrawl-delay: 10.5"), 11)
        with self.assertRaises(ValueError):
            blogs.crawl_delay("User-agent: *\nCrawl-delay: 86400")

    def test_challenge_page_is_a_failure(self):
        calls = []

        def get(url):
            calls.append(url)
            return "" if url.endswith("robots.txt") else "<html>Just a moment...</html>"

        with self.assertRaises(ValueError):
            blogs.fetch_posts(BLOG, "2025-01-01", get=get, sleep=lambda _s: None)
        self.assertEqual(len(calls), 2)  # 不再細分重抓

    def test_exactly_full_last_page(self):
        def get(url):
            if url.endswith("robots.txt"):
                return ""
            if "&page=2&" in url:
                raise urllib.error.HTTPError(url, 400, "past the end", {}, None)
            return json.dumps([wp(f"某店{n}", "", link=f"https://blog.example/{n}") for n in range(100)])

        self.assertEqual(len(blogs.fetch_posts(BLOG, "2025-01-01", get=get, sleep=lambda _s: None)), 100)

    def test_old_cache_scope_is_migrated(self):
        old = {"blog.example": {"fetched_at": "2026-12-15", "facts": 2, "posts": [
            {"title": "[新北板橋]某店", "url": "https://blog.example/1", "date": "2026-12-01", "taipei_scope": "outside"},
            {"title": "[桃園]某店", "url": "https://blog.example/2", "date": "2026-12-01", "taipei_scope": "outside"},
            {"title": "【東門】某店", "url": "https://blog.example/3", "date": "2026-12-01", "taipei_scope": "taipei"}]}}

        def down(_blog, _since):
            raise urllib.error.URLError("down")

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "blogs.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
            path = Path(tmp) / "c.json"
            path.write_text(json.dumps({"blogs": [dict(BLOG)]}), encoding="utf-8")
            posts, _ = live.collect_blogs(tmp, TODAY, path, down)
        self.assertEqual({p["url"][-1]: p["scope"] for p in posts}, {"1": "new_taipei", "2": "outside", "3": "taipei"})
        self.assertFalse(any("taipei_scope" in p for p in posts))

    def test_one_failing_blog_keeps_its_old_posts(self):
        config = {"blogs": [dict(BLOG), {**BLOG, "name": "乙", "host": "b.example"}]}
        mode = {"fail": False}

        def fetch(blog, since, **_limit):
            if mode["fail"] and blog["host"] == "b.example":
                raise urllib.error.URLError("down")
            return [{"title": "t", "url": f"https://{blog['host']}/{since}", "date": "2026-12-01",
                     "source": blog["name"], "scope": "taipei"}]

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            posts, _ = live.collect_blogs(tmp, TODAY, path, fetch)
            self.assertEqual(len(posts), 2)
            mode["fail"] = True
            posts, status = live.collect_blogs(tmp, date(2026, 12, 16), path, fetch)
            self.assertEqual([s["updated_at"] for s in status], ["2026-12-16", "2026-12-15"])
            self.assertIn("https://b.example/2025-12-15", [p["url"] for p in posts])

            # 抽取欄位改版時要重新回溯一年，而不是只抓增量
            mode["fail"], version = False, blogs.FACTS_VERSION
            blogs.FACTS_VERSION += 1
            try:
                posts, _ = live.collect_blogs(tmp, date(2026, 12, 16), path, fetch)
            finally:
                blogs.FACTS_VERSION = version
            self.assertIn("https://blog.example/2025-12-16", [p["url"] for p in posts])

            def refused(_blog, _since, **_limit):
                raise blogs.RobotsDisallowed("x")
            self.assertEqual(live.collect_blogs(tmp, TODAY, path, refused)[0], [])


class TestRepeatedPrices(unittest.TestCase):
    def test_footer_price_is_dropped(self):
        """推薦文章裡的「火鍋吃到飽平日440元起」每篇都有，不是這家店的價格。"""
        posts = [{"price": {"basis": "stated", "amount": 440, "tier": "low"}} for _ in range(8)]
        posts += [{"price": {"basis": "stated", "amount": 900, "tier": "mid"}}, {"price": {"basis": "menu", "tier": "low"}}, {}]
        self.assertEqual([p.get("price", {}).get("amount") for p in blogs.drop_repeated_prices(posts)], [None] * 8 + [900, None, None])
        few = [{"price": {"basis": "stated", "amount": 100, "tier": "low"}} for _ in range(3)]
        self.assertEqual(len([p for p in blogs.drop_repeated_prices(few) if "price" in p]), 3)


class TestLocator(unittest.TestCase):
    def find(self, shops, title, **item):
        r, _score, rule = locate.Locator(shops).find({"title": title, **item})
        return (r and r["osm_id"]), rule

    def test_night_market_is_not_a_shop(self):
        shops = [shop("光華夜市", 1, district="前鎮區")]
        self.assertEqual(self.find(shops, "【高雄】富華麵館之家。光華夜市美食推薦", district="前鎮區")[1], "name_not_found")

    def test_chain_without_address(self):
        far = [shop("茶湯會", n, lat=22.6 + n / 50, district=d) for n, d in enumerate(("苓雅區", "三民區", "左營區", "大安區", "台東市"), 1)]
        title = "【茶湯會】高雄青年一店質感大升級"
        self.assertEqual(self.find(far, title, district="苓雅區", address="高雄市苓雅區青年一路1號")[1], "chain_unconfirmed")
        self.assertEqual(self.find(far[:1], title, district="苓雅區", address="高雄市苓雅區青年一路1號")[1], "name_district")

    def test_same_name_far_from_the_address(self):
        """嘉義真有兩家「噴水」：地圖上沒寫門牌的那家離同一條路的鄰居 1.8 公里。"""
        shops = [shop("噴水火雞肉飯", 1, lat=23.4806, lng=120.4289, district="嘉義西區"),
                 shop("某某炸雞", 2, lat=23.4796, lng=120.4469, district="嘉義西區")]
        shops[1]["address"] = "嘉義市西區中山路417號"
        item = {"district": "嘉義西區", "address": "嘉義市西區中山路325號"}
        self.assertEqual(self.find(shops, "【嘉義美食】噴水火雞肉飯，好吃", **item)[1], "far_from_address")
        shops[0].update(lat=23.4797, lng=120.4490)
        self.assertEqual(self.find(shops, "【嘉義美食】噴水火雞肉飯，好吃", **item)[1], "name_district")

    def test_title_names_another_district(self):
        shops = [shop("鋒勝豚王豬排亭", 1, district="苓雅區")]
        self.assertEqual(self.find(shops, "楠梓也能吃到 鋒勝豚王豬排亭，苓雅區最強豬排", scope="kaohsiung")[1], "district_mismatch")
        self.assertEqual(self.find(shops, "鋒勝豚王豬排亭，苓雅區最強豬排", scope="kaohsiung")[1], "unique_name")

    def test_address_or_phone_with_name(self):
        shops = [shop("小店", 1, **{"addr:full": "台北市大安區金華街1號", "phone": "+886 2 2345 6789"})]
        self.assertEqual(self.find(shops, "超讚的小店", address="台北市大安區金華街1號"), (1, "address"))
        self.assertEqual(self.find(shops, "超讚的小店", phone="23456789"), (1, "phone"))
        self.assertIsNone(self.find(shops, "隔壁新開的餐廳", address="台北市大安區金華街1號")[0])

    def test_name_needs_district_support(self):
        shops = [shop("春水堂", 1), shop("春水堂", 2, lat=25.09, district="士林區")]
        self.assertEqual(self.find(shops, "【天母】春水堂｜珍奶", district="士林區"), (2, "name_district"))
        self.assertEqual(self.find(shops, "春水堂｜珍奶", district="內湖區"), (None, "district_mismatch"))
        self.assertEqual(self.find(shops, "春水堂｜珍奶")[1], "ambiguous_branch")

    def test_different_door_in_same_district_is_not_guessed(self):
        shops = [shop("阿明麵店老店", 1, **{"addr:full": "台北市大安區金華街1號"})]
        self.assertEqual(self.find(shops, "阿明麵店老店", district="大安區",
                                   address="台北市大安區信義路三段9號")[1], "address_mismatch")

    def test_other_branch_in_same_district_is_not_guessed(self):
        shops = [shop("麵匡匡拉麵食堂", 1, district="中壢區", branch="中壢新明店")]
        title = "【麵匡匡拉麵食堂中壢%s店】內壢拉麵推薦"
        self.assertEqual(self.find(shops, title % "文化二", district="中壢區")[1], "branch_mismatch")
        self.assertEqual(self.find(shops, title % "新明", district="中壢區")[0], 1)
        self.assertEqual(self.find(shops, "麵匡匡拉麵食堂｜中壢排隊名店", district="中壢區")[0], 1)

    def test_generic_and_midsentence_names_ignored(self):
        shops = [shop("牛肉麵", 1), shop("好滋味", 2)]
        self.assertIsNone(self.find(shops, "牛肉麵｜大安", district="大安區")[0])
        self.assertIsNone(self.find(shops, "阿嬤的好滋味", district="大安區")[0])

    def test_descriptions_later_in_title_are_not_names(self):
        shops = [shop("古早味", 1), shop("胖老闆", 2), shop("鴨血之家", 3)]
        self.assertIsNone(self.find(shops, "【東門美食】古早味點心攤", district="大安區")[0])
        self.assertIsNone(self.find(shops, "【東門美食】某某麵舖 排隊人氣麵 鴨血之家", district="大安區")[0])
        self.assertEqual(self.find(shops, "【東門美食】胖老闆小館", district="大安區")[0], 2)
        self.assertIsNone(self.find(shops, "【東門美食】胖老闆的兒子", district="大安區")[0])

    def test_district_in_title(self):
        self.assertEqual(locate.district_in_title("[食記] 某某麵 台北大同 好吃"), "大同區")
        self.assertIsNone(locate.district_in_title("[食記] 大同電鍋"))

    def test_leading_place(self):
        self.assertEqual(matching.leading_place(matching.fold("大安鼎泰豐")), "大安")


if __name__ == "__main__":
    unittest.main()
