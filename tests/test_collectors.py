import unittest
from pathlib import Path

from pipeline.collectors import osm, ptt, rss

FIXTURES = Path(__file__).parent / "fixtures"


class TestPtt(unittest.TestCase):
    def test_parse_push_count(self):
        self.assertEqual(ptt.parse_push_count(""), 0)
        self.assertEqual(ptt.parse_push_count("爆"), 100)
        self.assertEqual(ptt.parse_push_count("12"), 12)
        self.assertEqual(ptt.parse_push_count("X2"), -20)

    def test_category_filter(self):
        self.assertTrue(ptt.is_food_review("[食記] 某店"))
        self.assertTrue(ptt.is_food_review("[心得] 某店"))
        self.assertTrue(ptt.is_food_review("Fw: [食記] 某店"))
        self.assertFalse(ptt.is_food_review("[請益] 推薦火鍋"))
        self.assertTrue(ptt.is_question("[請益] 推薦火鍋"))

    def test_parse_board_index(self):
        html = (FIXTURES / "ptt_index.html").read_text(encoding="utf-8")
        posts = ptt.parse_board_index(html)
        self.assertEqual(len(posts), 3)  # 刪文被略過
        self.assertEqual(posts[0]["push_count"], 100)
        self.assertTrue(posts[0]["is_review"])
        self.assertEqual(posts[0]["author"], "sample_user")
        self.assertTrue(posts[0]["url"].startswith("https://www.ptt.cc/bbs/Food/"))
        self.assertTrue(posts[1]["is_question"])
        self.assertEqual(posts[2]["push_count"], -20)

    def test_parse_article_counts_only(self):
        html = (FIXTURES / "ptt_article.html").read_text(encoding="utf-8")
        article = ptt.parse_article(html)
        self.assertEqual(article["push"], 2)
        self.assertEqual(article["boo"], 1)
        self.assertEqual(article["neutral"], 1)
        self.assertIn("範例麻辣火鍋", article["title"])
        self.assertNotIn("content", article)  # 不保存內文


class TestRss(unittest.TestCase):
    def test_parse_rss(self):
        items = rss.parse_feed((FIXTURES / "feed.xml").read_bytes())
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["date"], "2026-11-20")
        self.assertEqual(items[0]["source"], "範例美食部落格")
        self.assertNotIn("<p>", items[0]["summary"])

    def test_parse_atom(self):
        items = rss.parse_feed((FIXTURES / "atom.xml").read_bytes())
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://example.com/cafe")
        self.assertEqual(items[0]["date"], "2026-12-05")


class TestOsm(unittest.TestCase):
    def test_build_query(self):
        query = osm.build_overpass_query()
        self.assertIn('[out:json]', query)
        self.assertIn('"amenity"="restaurant"', query)

    def test_parse_response(self):
        payload = {
            "elements": [
                {"type": "node", "id": 1, "lat": 25.03, "lon": 121.56,
                 "tags": {"name": "範例餐廳", "amenity": "restaurant",
                          "cuisine": "taiwanese;hotpot", "addr:district": "大安區",
                          "addr:street": "範例路", "addr:housenumber": "1號"}},
                {"type": "way", "id": 2, "center": {"lat": 25.04, "lon": 121.57},
                 "tags": {"name": "範例咖啡", "amenity": "cafe"}},
                {"type": "node", "id": 3, "lat": 25.0, "lon": 121.5, "tags": {}},
                {"type": "node", "id": 4, "lat": 25.0, "lon": 121.5, "tags": {"name": "範例食堂 (已停業)", "amenity": "restaurant"}},
            ]
        }
        restaurants = osm.parse_overpass_response(payload)
        self.assertEqual(len(restaurants), 2)  # 無名、店名註明停業的略過
        self.assertEqual(restaurants[0]["cuisine"], ["taiwanese", "hotpot"])
        self.assertEqual(restaurants[0]["district"], "大安區")
        self.assertEqual(restaurants[1]["lat"], 25.04)
        self.assertIsNone(restaurants[0]["place_id"])


class TestPttSearchAndOsmRelation(unittest.TestCase):
    def test_board_search_url(self):
        url = ptt.board_search_url("台北")
        self.assertTrue(url.startswith("https://www.ptt.cc/bbs/Food/search?q="))
        self.assertNotIn("台北", url)  # 已 URL-encode

    def test_osm_query_includes_relation(self):
        query = osm.build_overpass_query()
        self.assertIn('relation["amenity"="restaurant"]', query)
        self.assertIn("out center tags;", query)


if __name__ == "__main__":
    unittest.main()
