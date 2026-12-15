import copy
import unittest

from pipeline import merge


def seed_restaurant(**overrides):
    base = {
        "id": "seed-ramen",
        "name": "範例拉麵",
        "branch": None,
        "district": "中山區",
        "cuisine": ["拉麵"],
        "address": "台北市中山區範例街2號",
        "lat": 25.0521,
        "lng": 121.5208,
        "phone": None,
        "website": None,
        "place_id": None,
        "price_level": None,
        "tags": [],
        "sample": True,
        "source": "seed",
        "articles": [],
        "ptt_posts": [],
    }
    base.update(overrides)
    return base


def poi(**overrides):
    base = {
        "id": "osm-node-1",
        "name": "範例拉麵",
        "branch": None,
        "district": "中山區",
        "cuisine": ["ramen", "japanese"],
        "address": "台北市中山區範例街2號",
        "lat": 25.05215,
        "lng": 121.52085,
        "phone": "+886-2-0000-0001",
        "website": None,
        "opening_hours": "Mo-Su 11:00-21:00",
        "place_id": None,
        "price_level": None,
        "tags": [],
        "source": "osm",
        "osm_id": 1,
        "articles": [],
        "ptt_posts": [],
    }
    base.update(overrides)
    return base


class TestMergeDuplicate(unittest.TestCase):
    def test_duplicate_merged_seed_priority_provenance(self):
        restaurants, report = merge.merge_restaurants([seed_restaurant()], [poi()])
        self.assertEqual(len(restaurants), 1)
        self.assertEqual(len(report["merged"]), 1)
        self.assertEqual(report["added"], [])
        merged = restaurants[0]
        self.assertEqual(merged["id"], "seed-ramen")          # 保留 seed id
        self.assertEqual(merged["address"], "台北市中山區範例街2號")  # seed 優先
        self.assertEqual(merged["phone"], "+886-2-0000-0001")       # OSM 補缺漏
        self.assertEqual(merged["opening_hours"], "Mo-Su 11:00-21:00")
        self.assertEqual(merged["osm_id"], 1)
        self.assertEqual(merged["cuisine"], ["拉麵", "日式"])       # 聯集 + 映射
        self.assertEqual(merged["provenance"]["name"], "seed")
        self.assertEqual(merged["provenance"]["phone"], "osm")
        self.assertEqual(merged["provenance"]["opening_hours"], "osm")

    def test_input_not_mutated(self):
        original = [seed_restaurant()]
        snapshot = copy.deepcopy(original)
        merge.merge_restaurants(original, [poi()])
        self.assertEqual(original, snapshot)

    def test_merge_by_address_without_coords(self):
        existing = seed_restaurant(lat=None, lng=None)
        restaurants, report = merge.merge_restaurants(
            [existing], [poi(lat=None, lng=None)])
        self.assertEqual(len(restaurants), 1)
        self.assertEqual(report["merged"][0]["reason"], "name_and_address")


class TestBranchesAndNew(unittest.TestCase):
    def test_same_name_far_branch_kept(self):
        far = poi(osm_id=2, lat=25.0931, lng=121.5262,
                  district="士林區", address="台北市士林區範例路99號")
        restaurants, report = merge.merge_restaurants([seed_restaurant()], [far])
        self.assertEqual(len(restaurants), 2)
        self.assertEqual(report["merged"], [])
        self.assertEqual(len(report["added"]), 1)
        new = restaurants[1]
        self.assertEqual(new["district"], "士林區")
        self.assertEqual(new["source"], "osm")

    def test_new_restaurant_stable_id_and_district_from_address(self):
        new_poi = poi(osm_id=3, name="範例壽司", cuisine=["sushi", "japanese"],
                      lat=25.0339, lng=121.5435, district=None,
                      address="台北市大安區範例路88號")
        first, _ = merge.merge_restaurants([], [new_poi])
        second, _ = merge.merge_restaurants([], [dict(new_poi)])
        self.assertEqual(first[0]["id"], second[0]["id"])  # 穩定 id
        self.assertTrue(first[0]["id"].startswith("restaurant-"))
        self.assertEqual(first[0]["district"], "大安區")
        self.assertEqual(first[0]["cuisine"], ["壽司", "日式"])
        self.assertEqual(first[0]["provenance"]["name"], "osm")

    def test_district_unknown_stays_none(self):
        new_poi = poi(osm_id=4, name="範例小館", district="某區",
                      address="範例路1號", lat=25.0, lng=121.5)
        restaurants, _ = merge.merge_restaurants([], [new_poi])
        self.assertIsNone(restaurants[0]["district"])  # 不猜

    def test_ascii_name_slug_id(self):
        new_poi = poi(osm_id=5, name="Sample Cafe", lat=25.01, lng=121.51,
                      district="大安區", address="台北市大安區範例路5號")
        restaurants, _ = merge.merge_restaurants([], [new_poi])
        self.assertTrue(restaurants[0]["id"].startswith("sample-cafe-"))


class TestPossibleDuplicates(unittest.TestCase):
    def test_different_name_same_location_not_merged(self):
        renamed = poi(osm_id=6, name="完全不同的店", lat=25.05211, lng=121.52081)
        restaurants, report = merge.merge_restaurants([seed_restaurant()], [renamed])
        self.assertEqual(len(restaurants), 2)  # 不自動合併
        self.assertEqual(len(report["possible_duplicates"]), 1)
        self.assertEqual(report["possible_duplicates"][0]["existing_id"], "seed-ramen")

    def test_max_distance_configurable(self):
        # 約 300m 外：預設 150m 不合併，放寬到 500m 則合併
        near = poi(osm_id=7, lat=25.0548, lng=121.5208)
        _, report_default = merge.merge_restaurants([seed_restaurant()], [near])
        self.assertEqual(report_default["merged"], [])
        _, report_wide = merge.merge_restaurants(
            [seed_restaurant()], [near], max_distance_m=500)
        self.assertEqual(len(report_wide["merged"]), 1)


class TestCuisineMap(unittest.TestCase):
    def test_map_and_unknown_kept(self):
        self.assertEqual(
            merge.map_cuisine(["ramen", "hotpot", "unknown_thing", "ramen"]),
            ["拉麵", "火鍋", "unknown_thing"],
        )


if __name__ == "__main__":
    unittest.main()
