import unittest

from pipeline import matching


class TestNormalize(unittest.TestCase):
    def test_fullwidth_and_punct(self):
        self.assertEqual(matching.normalize_name("ＡＢＣ 餐廳！"), "abc餐厅")

    def test_trad_simp_common_chars(self):
        self.assertEqual(
            matching.normalize_name("臺北牛肉麵館"),
            matching.normalize_name("台北牛肉面馆"),
        )

    def test_branch_suffix_removed(self):
        self.assertEqual(matching.normalize_name("島語自助餐廳（南港店）"), "岛语自助餐厅")
        self.assertEqual(matching.normalize_name("範例火鍋旗艦店"), "范例火锅")


class TestSimilarityAndConfidence(unittest.TestCase):
    def test_identical_name(self):
        self.assertEqual(matching.name_similarity("範例拉麵", "範例拉麵"), 1.0)

    def test_different_name_low(self):
        self.assertLess(matching.name_similarity("範例拉麵", "範例咖啡"), 0.7)

    def test_haversine(self):
        dist = matching.haversine_m(25.033, 121.565, 25.034, 121.565)
        self.assertTrue(90 < dist < 130)
        self.assertIsNone(matching.haversine_m(None, 121.5, 25.0, 121.5))

    def test_southern_place_words(self):
        self.assertEqual(matching.split_branch("某某拉麵左營店")[0], "某某拉麵")
        self.assertNotIn("義大", matching.split_branch("米蘭諾義大利店")[1] or "")
        for name in ("安平豆花", "三多", "安平小館"):  # 地名開頭但有辨識力，要能歸戶
            self.assertIsNone(matching._FOLDED_GENERIC_RE.fullmatch(matching.normalize_name(name)), name)

    def test_branch_mismatch_penalized(self):
        restaurant = {"id": "a", "name": "島語自助餐廳", "branch": "台北漢來店", "district": "南港區"}
        same = {"restaurant_name": "島語自助餐廳", "branch": "台北漢來店", "district": "南港區"}
        other = {"restaurant_name": "島語自助餐廳", "branch": "台北大巨蛋店", "district": "信義區"}
        self.assertGreater(matching.confidence(same, restaurant), matching.confidence(other, restaurant))
        self.assertGreaterEqual(matching.confidence(same, restaurant), 0.93)


class TestMatchItems(unittest.TestCase):
    def test_two_character_name_needs_district(self):
        """「新竹迎曦」是飯店，不能連到竹東的「迎曦早餐」；寫了同一區才算。"""
        shop = {"id": "r1", "name": "迎曦早餐", "district": "竹東鎮"}
        for district, expected in ((None, 0), ("竹東鎮", 1)):
            matched, _ = matching.match_items([{"restaurant_name": "迎曦", "district": district}], [shop])
            self.assertEqual(len(matched), expected, district)

    def test_match_and_queue(self):
        restaurants = [
            {"id": "r1", "name": "範例麻辣火鍋", "branch": "大安店", "district": "大安區"},
            {"id": "r2", "name": "範例拉麵", "district": "中山區"},
        ]
        items = [
            {"restaurant_name": "範例麻辣火鍋", "branch": "大安店", "district": "大安區"},
            {"restaurant_name": "不存在的餐廳", "district": "士林區"},
        ]
        matched, queue = matching.match_items(items, restaurants, threshold=0.93)
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0][1]["id"], "r1")
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["reason"], "below_threshold")


if __name__ == "__main__":
    unittest.main()
