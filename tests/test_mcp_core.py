"""MCP 查詢邏輯：離線，不需要安裝 mcp 套件。"""
import json
import tempfile
import unittest
import unittest.mock
import urllib.error
from datetime import date
from io import BytesIO
from pathlib import Path

from taipei_food_mcp import core

PAYLOAD = {
    "meta": {"ptt_updated_at": "2026-12-15", "blogs": [{"name": "甲", "url": "https://a.example/", "posts": 1}]},
    "restaurants": [
        {"id": "node-1", "name": "阿明牛肉麵", "district": "大安區", "cuisine": ["牛肉麵"], "lat": 25.03, "lng": 121.54,
         "address": "臺北市大安區永康街1號", "price": {"tier": "mid", "basis": "stated", "amount": 600}, "opening_hours": "Mo-Su 11:00-21:00",
         "articles": [{"title": "好吃\u200b的\n麵" + "長" * 300, "url": "https://a.example/1", "date": "2026-12-01", "source": "甲",
                       "sponsored": True}],
         "score": {"overall": None, "samples": 1, "ranked": False}},
        {"id": "node-2", "name": "某某咖啡", "district": "士林區", "cuisine": ["咖啡"], "price": {"tier": "low", "basis": "type"}, "lat": 25.09, "lng": 121.52},
        {"id": "node-3", "name": "無座標小館", "district": "大安區",
         "michelin": {"award": "bib", "year": 2026, "names": ["No Map"]},
         "info": {"checked": "2026-12-21", "status": "暫停營業", "reserve": "online", "booking_url": "https://b.example/",
                  "sources": {"price": "https://b.example/menu"}}}],
    "latest_posts": [
        {"title": "[食記] 台北 阿明", "url": "https://www.ptt.cc/x", "date": "2026-12-10", "source": "ptt",
         "author": "u", "push_count": 5},
        {"title": "【東門】阿明", "url": "https://a.example/1", "date": "2026-10-01", "source": "甲",
         "district": "大安區", "sponsored": True, "restaurant_id": "node-1",
         "price": {"tier": "mid", "basis": "stated", "amount": 600}}]}


def store():
    tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(PAYLOAD, tmp)
    tmp.close()
    s = core.Store(source=tmp.name)
    s.index()
    Path(tmp.name).unlink()
    return s


class TestSearch(unittest.TestCase):
    def setUp(self):
        self.store = store()

    def ids(self, **kw):
        return [r["id"] for r in core.search_restaurants(self.store, **kw)["restaurants"]]

    def test_filters(self):
        self.assertEqual(self.ids(), ["node-1", "node-2", "node-3"])  # 有食記的在前
        self.assertEqual(self.ids(query="永康街 牛肉麵"), ["node-1"])
        self.assertEqual(self.ids(query="台北市大安"), ["node-1", "node-3"])  # 臺／台 視為相同；沒登錄地址的也找得到
        self.assertEqual(self.ids(district="大安"), ["node-1", "node-3"])
        self.assertEqual(self.ids(cuisine="咖啡"), ["node-2"])
        self.assertEqual(self.ids(with_reviews_only=True), ["node-1"])
        self.assertEqual(self.ids(limit=1), ["node-1"])

    def test_michelin(self):
        self.assertEqual(self.ids(michelin="any"), ["node-3"])
        self.assertEqual(self.ids(michelin="bib", query="nomap"), ["node-3"])  # 指南用的店名也搜得到
        self.assertEqual(self.ids(michelin="star"), [])
        self.assertEqual(core.search_restaurants(self.store, michelin="bib")["restaurants"][0]["michelin"],
                         {"award": "必比登推介", "guide_year": 2026})
        self.assertNotIn("michelin", core.search_restaurants(self.store, query="咖啡")["restaurants"][0])
        self.assertEqual(core.list_options(self.store)["michelin"]["必比登推介"], 1)
        with self.assertRaises(core.FoodError):
            self.ids(michelin="plate")

    def test_position_estimated_from_a_neighbour(self):
        with unittest.mock.patch.dict(PAYLOAD["restaurants"][0], {"at": "near"}), unittest.mock.patch.dict(PAYLOAD["restaurants"][1], {"at": "door"}):
            s = store()
        near, door = (core.get_restaurant(s, i)["restaurant"] for i in ("node-1", "node-2"))
        self.assertTrue(core.search_restaurants(s, query="永康街")["restaurants"][0]["location_estimated"])
        self.assertIn("推估", near["source_note"])
        self.assertIn("門牌資料", door["source_note"])
        self.assertNotIn("location_estimated", door)
        self.assertNotIn("source_note", core.get_restaurant(s, "node-3")["restaurant"])

    def test_nearby(self):
        result = core.search_restaurants(self.store, latitude=25.031, longitude=121.54)
        self.assertEqual([r["id"] for r in result["restaurants"]], ["node-1"])
        self.assertAlmostEqual(result["restaurants"][0]["distance_m"], 111, delta=2)

    def test_price(self):
        result = core.search_restaurants(self.store, price="mid")
        self.assertEqual([r["id"] for r in result["restaurants"]], ["node-1"])
        self.assertEqual(result["excluded_price_unknown"], 1)
        price = result["restaurants"][0]["price_per_person"]
        self.assertEqual((price["about_twd"], price["estimated"]), (600, False))
        cheap = core.search_restaurants(self.store, price="low")["restaurants"][0]["price_per_person"]
        self.assertTrue(cheap["estimated"])
        self.assertNotIn("about_twd", cheap)
        unknown = core.get_restaurant(self.store, "node-3")["restaurant"]
        self.assertIsNone(unknown["price_per_person"])
        posts = core.search_food_posts(self.store, price="mid", today=date(2026, 12, 15))["posts"]
        self.assertEqual([p["url"] for p in posts], ["https://a.example/1"])
        with self.assertRaisesRegex(core.FoodError, "500"):
            core.search_restaurants(self.store, price="cheap")

    def test_errors_say_what_is_allowed(self):
        for kw, text in (({"district": "板橋區"}, "大安區"), ({"cuisine": "法國菜"}, "牛肉麵"),
                         ({"latitude": 25.0}, "longitude"), ({"latitude": 35.6, "longitude": 139.7}, "台北")):
            with self.assertRaisesRegex(core.FoodError, text):
                core.search_restaurants(self.store, **kw)
        with self.assertRaisesRegex(core.FoodError, "search_restaurants"):
            core.get_restaurant(self.store, "nope")

    def test_empty_result_points_to_posts(self):
        self.assertIn("search_food_posts", core.search_restaurants(self.store, query="沒有這家")["hint"])

    def test_detail_and_third_party_text(self):
        shop = core.get_restaurant(self.store, "node-1")["restaurant"]
        self.assertEqual(shop["opening_hours"], "Mo-Su 11:00-21:00")
        title = shop["reviews"][0]["title"]
        self.assertTrue(title.startswith("好吃的 麵"))
        self.assertEqual(len(title), 200)
        self.assertTrue(shop["reviews"][0]["possibly_sponsored"])

    def test_checked_info(self):
        shop = core.get_restaurant(self.store, "node-3")["restaurant"]
        self.assertEqual((shop["status"], shop["reservation"], shop["booking_url"]), ("暫停營業", "可線上訂位", "https://b.example/"))
        self.assertEqual(shop["checked"], {"date": "2026-12-21", "sources": {"price": "https://b.example/menu"}})
        price = core._price({"tier": "high", "basis": "curated", "amount": 3200, "note": "晚餐套餐"})
        self.assertEqual((price["about_twd"], price["about"], price["estimated"]), (3200, "晚餐套餐", False))
        self.assertNotIn("checked", core.get_restaurant(self.store, "node-1")["restaurant"])

    def test_posts(self):
        def urls(**kw):
            return [p["url"] for p in core.search_food_posts(self.store, today=date(2026, 12, 15), **kw)["posts"]]
        self.assertEqual(len(urls(query="阿明")), 2)
        self.assertEqual(urls(source="ptt"), ["https://www.ptt.cc/x"])
        self.assertEqual(urls(since_days=30), ["https://www.ptt.cc/x"])
        self.assertEqual(urls(exclude_sponsored=True), ["https://www.ptt.cc/x"])
        self.assertEqual(urls(district="大安區"), ["https://a.example/1"])


class TestStore(unittest.TestCase):
    def test_posts_without_combined_list(self):
        index = core.Index({"restaurants": PAYLOAD["restaurants"]})
        self.assertEqual([p["restaurant_id"] for p in index.posts], ["node-1"])

    def test_cache_refresh_and_stale_fallback(self):
        now, calls, state = [1000.0], [], {"up": True}

        def opener(_request, timeout):
            calls.append(now[0])
            if not state["up"]:
                raise urllib.error.URLError("down")
            return BytesIO(json.dumps(PAYLOAD).encode())

        with tempfile.TemporaryDirectory() as tmp:
            def new():
                return core.Store("https://x.example/d.json", Path(tmp) / "c.json", lambda: now[0], opener)
            first = new()
            first.index()
            new().index()
            self.assertEqual(len(calls), 1)  # 新行程沿用磁碟快取
            now[0] += core.CACHE_SECONDS + 1
            state["up"] = False
            self.assertIn("warning", core.list_options(first))
            state["up"] = True
            now[0] += core.CACHE_SECONDS + 1
            self.assertNotIn("warning", core.list_options(first))

    def test_no_network_and_no_cache(self):
        def opener(_request, timeout):
            raise urllib.error.URLError("down")
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(core.FoodError, "網路"):
            core.Store("https://x.example/d.json", Path(tmp) / "c.json", opener=opener).index()


class TestCities(unittest.TestCase):
    """0.6 起涵蓋新北市：district 可給整個市，回傳帶 city。"""

    def setUp(self):
        payload = {
            "meta": {"cities": {"台北市": ["大安區"], "新北市": ["板橋區", "淡水區"]}},
            "restaurants": [
                {"id": "node-1", "name": "阿明牛肉麵", "district": "大安區", "lat": 25.03, "lng": 121.54},
                {"id": "node-2", "name": "板橋小吃", "district": "板橋區", "lat": 25.01, "lng": 121.46},
                {"id": "node-3", "name": "淡水阿給", "district": "淡水區", "lat": 25.17, "lng": 121.44}],
            "latest_posts": [
                {"title": "[食記] 新北 某店", "url": "https://www.ptt.cc/y", "date": "2026-12-10",
                 "source": "ptt", "city": "新北市"}]}
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(payload, tmp)
        tmp.close()
        self.store = core.Store(source=tmp.name)
        self.store.index()
        Path(tmp.name).unlink()

    def ids(self, **kw):
        return sorted(r["id"] for r in core.search_restaurants(self.store, **kw)["restaurants"])

    def test_whole_city(self):
        self.assertEqual(self.ids(district="新北市"), ["node-2", "node-3"])
        self.assertEqual(self.ids(district="新北"), ["node-2", "node-3"])
        self.assertEqual(self.ids(district="台北"), ["node-1"])
        self.assertEqual(self.ids(district="板橋"), ["node-2"])
        self.assertEqual(self.ids(query="新北市 阿給"), ["node-3"])

    def test_city_in_results_and_posts(self):
        shop = core.search_restaurants(self.store, district="淡水區")["restaurants"][0]
        self.assertEqual(shop["city"], "新北市")
        posts = core.search_food_posts(self.store, district="新北市", today=date(2026, 12, 20))["posts"]
        self.assertEqual([p["city"] for p in posts], ["新北市"])

    def test_landmark_names(self):
        index = core.Index({"restaurants": [{"id": "a", "name": "某店", "district": "恆春鎮"}],
                            "meta": {"cities": {"屏東縣": ["恆春鎮", "琉球鄉"]}, "official_names": {"恆春鎮": "屏東縣恆春鎮", "琉球鄉": "屏東縣琉球鄉"}}})
        self.assertEqual(index.district("墾丁"), "恆春鎮")
        self.assertEqual(index.district("小琉球"), "琉球鄉")
        index = core.Index({"restaurants": [{"id": "a", "name": "某店", "district": "南竿鄉"}, {"id": "b", "name": "某店", "district": "烈嶼鄉"}],
                            "meta": {"cities": {"連江縣": ["南竿鄉"], "金門縣": ["烈嶼鄉"]}}})
        for value, place in (("馬祖", "連江縣"), ("連江", "連江縣"), ("馬祖南竿", "南竿鄉"), ("南竿", "南竿鄉"), ("小金門", "烈嶼鄉"), ("金門", "金門縣")):
            self.assertEqual(index.district(value), place, value)
        self.assertEqual([shop for shop, text in index.shop_text.items() if "馬祖" in text], ["a"])  # 店家資料只寫連江縣

    def test_island_coordinates_accepted(self):
        for lat, lng in ((23.565, 119.566), (24.433, 118.317), (26.15, 119.927), (26.366, 120.49)):  # 馬公、金城、南竿、東引
            core.search_restaurants(self.store, latitude=lat, longitude=lng)
        with self.assertRaises(core.FoodError):
            core.search_restaurants(self.store, latitude=24.0, longitude=119.0)  # 台灣海峽

    def test_new_taipei_coordinates_accepted(self):
        found = core.search_restaurants(self.store, latitude=25.17, longitude=121.44, radius_m=500)
        self.assertEqual([r["id"] for r in found["restaurants"]], ["node-3"])
        with self.assertRaises(core.FoodError):
            core.search_restaurants(self.store, latitude=21.5, longitude=120.74)  # 恆春外海
        with self.assertRaises(core.FoodError) as err:
            core.search_restaurants(self.store, district="沖繩")
        self.assertIn("新北市", str(err.exception))


class TestSameNamedDistricts(unittest.TestCase):
    """0.7 起台中也有大安區，新竹、台中都有東區；新竹市與新竹縣合成一區。"""

    def setUp(self):
        shops = [("大安區", 1), ("台中大安區", 2), ("台中東區", 3), ("新竹東區", 4), ("竹北市", 5), ("前鎮區", 6)]
        self.index = core.Index({
            "meta": {"cities": {"台北市": ["大安區"], "新竹縣市": ["新竹東區", "竹北市"], "台中市": ["台中大安區", "台中東區"], "高雄市": ["前鎮區", "永安區"]},
                     "official_names": {"台中大安區": "台中市大安區", "台中東區": "台中市東區",
                                        "新竹東區": "新竹市東區", "竹北市": "新竹縣竹北市"}},
            "restaurants": [{"id": str(n), "name": "某店", "district": d} for d, n in shops], "latest_posts": []})

    def ids(self, value):
        place = self.index.district(value)
        return [r["id"] for r in self.index.shops if self.index.in_place(place, r["district"])]

    def test_names(self):
        for value, ids in (("大安", ["1"]), ("大安區", ["1"]), ("台北市大安區", ["1"]), ("臺中市大安區", ["2"]),
                           ("台中大安", ["2"]), ("台中東區", ["3"]), ("新竹市東區", ["4"]), ("竹北", ["5"]), ("高雄前鎮", ["6"]), ("前鎮區", ["6"]), ("永安區", []),
                           ("台中", ["2", "3"]), ("新竹", ["4", "5"]), ("新竹市", ["4"]), ("新竹縣", ["5"])):
            self.assertEqual(self.ids(value), ids, value)

    def test_same_short_name_different_suffix(self):
        index = core.Index({"meta": {"cities": {"台北市": ["大同區"], "宜蘭縣": ["大同鄉", "宜蘭市"]}}, "latest_posts": [],
                            "restaurants": [{"id": str(n), "name": "某店", "district": d} for n, d in enumerate(("大同區", "大同鄉", "宜蘭市"))]})
        for value, place in (("大同鄉", "大同鄉"), ("大同區", "大同區"), ("大同", "大同區"), ("宜蘭大同", "大同鄉"),
                             ("宜蘭縣大同鄉", "大同鄉"), ("宜蘭", "宜蘭縣"), ("宜蘭市", "宜蘭市")):
            self.assertEqual(index.district(value), place, value)

    def test_chiayi_city_and_county(self):
        places = {"嘉義縣市": {"嘉義東區": "嘉義市東區", "竹崎鄉": "嘉義縣竹崎鄉"}, "台東縣": {"台東市": "台東縣台東市", "東河鄉": "台東縣東河鄉"},
                  "雲林縣": {"台西鄉": "雲林縣台西鄉", "東勢鄉": "雲林縣東勢鄉"}, "台中市": {"東勢區": "台中市東勢區"}}
        index = core.Index({
            "meta": {"cities": {city: list(names) for city, names in places.items()},
                     "official_names": {k: v for names in places.values() for k, v in names.items()}},
            "restaurants": [{"id": d, "name": "某店", "district": d} for names in places.values() for d in names],
            "latest_posts": [{"title": "嘉義 某某", "url": "https://x.example/1", "date": "2026-12-20", "city": "嘉義縣市"}]})
        for value, place in (("嘉義", "嘉義縣市"), ("嘉義市", "嘉義市"), ("嘉義縣", "嘉義縣"), ("嘉義市東區", "嘉義東區"), ("奮起湖", "竹崎鄉"),
                             ("都蘭", "東河鄉"), ("臺東", "台東縣"), ("臺東市", "台東市"), ("臺西鄉", "台西鄉"), ("東勢鄉", "東勢鄉"), ("東勢區", "東勢區")):
            self.assertEqual(index.district(value), place, value)

        class Store:
            @staticmethod
            def index():
                return index
        with unittest.mock.patch.object(core, "_envelope", lambda _store, _index, **body: body):
            body = core.search_food_posts(Store, district="嘉義市", today=date(2026, 12, 25))
            self.assertEqual(body["total"], 0)
            self.assertIn("1 篇標題只寫「嘉義」", body["note"])
            self.assertNotIn("note", core.search_food_posts(Store, district="嘉義縣市", today=date(2026, 12, 25)))

    def test_ambiguous_name_lists_choices(self):
        with self.assertRaises(core.FoodError) as err:
            self.index.district("東區")
        self.assertIn("台中東區", str(err.exception))


if __name__ == "__main__":
    unittest.main()
