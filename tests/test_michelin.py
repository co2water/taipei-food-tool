"""米其林名單：資料檔完整性與標記規則（離線）。"""
import collections
import re
import unittest

from pipeline import cities, geo, michelin, prices, tidy

DAY = "(?:Mo|Tu|We|Th|Fr|Sa|Su|PH)"
TIMES = r"\d\d:\d\d-\d\d:\d\d(?:,\d\d:\d\d-\d\d:\d\d)*"
HOURS = re.compile(rf"{DAY}(?:-{DAY})?(?:,{DAY}(?:-{DAY})?)* (?:off|{TIMES})|{TIMES}")


def guide(*entries):
    base = {"award": "star1", "cuisine": ["法式"], "district": "大安區", "address": "台北市大安區某路1號",
            "lat": 25.03, "lng": 121.54}
    return {"meta": {"year": 2026}, "restaurants": [{**base, **e} for e in entries]}


def shop(name, lat=25.03, lng=121.54, **extra):
    return {"id": name, "name": name, "lat": lat, "lng": lng, "source": "osm", "cuisine": [], "district": "大安區", **extra}


class TestData(unittest.TestCase):
    def setUp(self):
        self.data = michelin.load()
        self.shops = self.data["restaurants"]

    def test_counts_match_the_published_list(self):
        def count(city):
            return collections.Counter(s["award"] for s in self.shops if cities.city_of(s["district"]) == city)
        self.assertEqual(count("taipei"), {"star3": 2, "star2": 9, "star1": 36, "bib": 37, "selected": 71})
        self.assertEqual(count("new_taipei"), {"bib": 18, "selected": 26})
        self.assertEqual(count("taoyuan"), {})  # 桃園不在指南範圍
        self.assertEqual(count("hsinchu"), {"star1": 1, "bib": 17, "selected": 36})
        self.assertEqual(count("taichung"), {"star3": 1, "star1": 5, "bib": 23, "selected": 34})
        self.assertEqual(count("tainan"), {"star1": 1, "bib": 30, "selected": 30})
        self.assertEqual(count("kaohsiung"), {"star1": 6, "bib": 21, "selected": 29})

    def test_entries_are_complete_and_unique(self):
        names = [s["name"] for s in self.shops]
        refs = [s["osm"] for s in self.shops if s.get("osm")]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(refs), len(set(refs)))
        for s in self.shops:
            self.assertIn(s["award"], michelin.AWARDS)
            self.assertTrue(s["address"].startswith(cities.official(s["district"])), s["name"])
            self.assertTrue(s["cuisine"], s["name"])
            self.assertFalse({s.get("osm")} & set(s.get("replaces", ())), s["name"])

    def test_positions_are_in_the_stated_district(self):
        locator = geo.DistrictLocator.load()
        wrong = [s["name"] for s in self.shops
                 if s["lat"] is not None and locator.locate(s["lat"], s["lng"]) != s["district"]]
        self.assertEqual(wrong, [])
        # 還沒有可靠座標的店要少，而且兩個座標要一起缺
        missing = [s["name"] for s in self.shops if s["lat"] is None or s["lng"] is None]
        self.assertEqual(missing, [s["name"] for s in self.shops if s["lat"] is None and s["lng"] is None])
        self.assertLessEqual(len(missing), 8)

    def test_checked_info_is_well_formed_and_sourced(self):
        for s in self.shops:
            info = s.get("info")
            if not info:
                continue
            with self.subTest(s["name"]):
                self.assertRegex(info["checked"], r"^20\d\d-\d\d-\d\d$")
                for key in ("phone", "website", "opening_hours", "booking_url", "price"):
                    if info.get(key):
                        self.assertRegex(info["sources"][key], r"^https?://")
                        self.assertNotRegex(info["sources"][key], r"guide\.michelin\.com|google\.|goo\.gl|ptt\.cc|dcard\.tw")
                for key in ("website", "booking_url"):
                    self.assertRegex(info.get(key) or "https://", r"^https?://")
                for rule in (info.get("opening_hours") or "Mo off").split("; "):
                    self.assertTrue(HOURS.fullmatch(rule), rule)
                self.assertIn(info.get("reserve"), (None, "online", "web", "phone", "walkin"))
                self.assertEqual(info.get("reserve") == "online", bool(info.get("booking_url")))
                if info.get("price"):
                    self.assertTrue(30 <= info["price"] <= 30000)
                    self.assertTrue(info["price_note"])


class TestApply(unittest.TestCase):
    def test_tags_by_osm_ref_and_keeps_osm_facts(self):
        shops = [shop("黃記滷肉飯", osm_ref="node/1", address="OSM 地址", cuisine=["滷肉飯"])]
        report = michelin.apply(shops, guide({"name": "黃記魯肉飯", "award": "bib", "osm": "node/1"}))
        self.assertEqual(report, {"tagged": 1, "added": 0})
        self.assertEqual(shops[0]["michelin"], {"award": "bib", "year": 2026, "names": ["黃記魯肉飯"]})
        self.assertEqual((shops[0]["address"], shops[0]["cuisine"]), ("OSM 地址", ["滷肉飯"]))

    def test_falls_back_to_same_name_nearby(self):
        shops = [shop("某某樓"), shop("別家")]  # OSM 重建了節點，編號和名單不同
        michelin.apply(shops, guide({"name": "某某樓", "osm": "node/gone"}))
        self.assertEqual(len(shops), 2)
        self.assertEqual(shops[0]["michelin"]["award"], "star1")
        self.assertNotIn("michelin", shops[1])

    def test_adds_missing_shop_with_stable_id(self):
        first, second = [shop("某某樓", lat=25.06)], []  # 同名但在別處：不是這一家
        self.assertEqual(michelin.apply(first, guide({"name": "某某樓"}))["added"], 1)
        michelin.apply(second, guide({"name": "某某樓"}))
        self.assertNotIn("michelin", first[0])
        self.assertEqual(first[1]["id"], second[0]["id"])
        self.assertTrue(second[0]["id"].startswith("michelin-"))
        self.assertEqual(tidy.compact(second[0])["michelin"]["award"], "star1")

    def test_checked_info_replaces_osm_but_blanks_do_not(self):
        shops = [shop("某某樓", osm_ref="node/1", phone="舊電話", opening_hours="Mo-Su 10:00-20:00")]
        sources = {"phone": "https://example.com/", "price": "https://example.com/menu"}
        michelin.apply(shops, guide({"name": "某某樓", "osm": "node/1", "info": {
            "checked": "2026-12-21", "phone": "+886 2 2581 5954", "price": 3200, "price_note": "晚餐套餐最低價",
            "reserve": "phone", "sources": sources}}))
        self.assertEqual(shops[0]["phone"], "+886 2 2581 5954")
        self.assertEqual(shops[0]["opening_hours"], "Mo-Su 10:00-20:00")
        self.assertEqual(shops[0]["info"], {"checked": "2026-12-21", "reserve": "phone", "sources": sources})
        self.assertEqual(prices.for_restaurant(shops[0]),
                         {"tier": "high", "basis": "curated", "amount": 3200, "note": "晚餐套餐最低價"})
        self.assertIn("info", tidy.compact(shops[0]))

    def test_shop_without_position_is_still_listed(self):
        shops = []
        michelin.apply(shops, guide({"name": "春餘園子", "award": "selected", "district": "淡水區",
                                     "address": "新北市淡水區泉州厝36號", "lat": None, "lng": None}))
        self.assertEqual((shops[0]["district"], shops[0]["lat"]), ("淡水區", None))
        self.assertNotIn("lat", tidy.compact(shops[0]))

    def test_drops_the_old_location_after_a_move(self):
        shops = [shop("logy", lat=25.035, osm_ref="node/9")]
        michelin.apply(shops, guide({"name": "logy", "replaces": ["node/9"]}))
        self.assertEqual([s["lat"] for s in shops], [25.03])


if __name__ == "__main__":
    unittest.main()
