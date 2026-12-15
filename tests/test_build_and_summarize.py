import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from pipeline import build as build_module
from pipeline import summarize
from pipeline.collectors import osm as osm_collector

ROOT = Path(__file__).resolve().parent.parent


class TestSummarize(unittest.TestCase):
    def test_price_mentions(self):
        self.assertEqual(
            summarize.extract_price_mentions("每人 NT$800，一碗 280 元，套餐 $1,200"),
            [280, 800, 1200],
        )

    def test_sentiment_and_sponsored(self):
        self.assertGreater(summarize.estimate_sentiment("好吃推薦必點"), 0.9)
        self.assertLess(summarize.estimate_sentiment("難吃失望不會再來"), 0.1)
        self.assertIsNone(summarize.estimate_sentiment("今天天氣晴"))
        self.assertTrue(summarize.detect_sponsored("本文為合作文，感謝廠商提供"))
        self.assertFalse(summarize.detect_sponsored("自費食記"))

    def test_extractive_summary(self):
        result = summarize.extractive_summary(
            ["麻辣火鍋湯頭濃郁，鴨血新鮮好吃，適合聚餐。每人約 NT$800，排隊等太久。"]
        )
        self.assertIn("火鍋", result["keywords"])
        self.assertEqual(result["price_mentions"], [800])
        self.assertTrue(result["pros"])
        self.assertEqual(result["method"], "extractive")

    def test_llm_stub_disabled_by_default(self):
        summarizer = summarize.LLMSummarizer()
        self.assertEqual(summarizer.summarize(["好吃推薦"])["method"], "extractive")


class TestBuildSample(unittest.TestCase):
    def test_sample_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "restaurants.json"
            queue = Path(tmp) / "review-queue.json"
            feed = build_module.load_json(ROOT / "data" / "sample-feed.json")
            osm_pois = osm_collector.parse_overpass_response(
                build_module.load_json(ROOT / "data" / "sample-osm.json"))
            result = build_module.build(
                ROOT / "data" / "seed.json", feed, out, queue,
                today=date(2026, 12, 14), osm_pois=osm_pois,
            )
            # seed 6 家 + OSM 合併 1 筆（範例拉麵）+ 新增 2 家（士林分店、範例壽司）
            self.assertEqual(result["restaurants"], 8)
            self.assertEqual(result["osm_merged"], 1)
            self.assertEqual(result["osm_added"], 2)
            self.assertEqual(result["matched_blog"], 3)   # 含抽取店名的範例咖啡
            self.assertEqual(result["matched_ptt"], 3)    # 含抽取店名的範例牛肉麵
            self.assertEqual(result["extracted_blog"], 1)
            self.assertEqual(result["extracted_ptt"], 1)
            self.assertEqual(result["queued"], 2)         # 低信心 1 + 抽不到店名 1

            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["meta"]["count"], 8)
            hotpot = next(r for r in data["restaurants"] if r["id"] == "sample-hotpot-daan")
            self.assertEqual(len(hotpot["articles"]), 1)
            self.assertEqual(len(hotpot["ptt_posts"]), 1)
            self.assertIsNotNone(hotpot["score"]["overall"])
            self.assertIn("火鍋", hotpot["summary"]["keywords"])

            island = next(r for r in data["restaurants"] if r["id"] == "sample-island-buffet-nangang")
            self.assertEqual(len(island["ptt_posts"]), 1)
            dome = next(r for r in data["restaurants"] if r["id"] == "sample-island-buffet-dome")
            self.assertEqual(len(dome["ptt_posts"]), 0)  # 分店不誤掛

            # OSM 合併：seed 範例拉麵補上電話/營業時間與 provenance，士林分店獨立保留
            ramen = next(r for r in data["restaurants"] if r["id"] == "sample-ramen-zhongshan")
            self.assertEqual(ramen["phone"], "+886-2-0000-0001")
            self.assertEqual(ramen["provenance"]["phone"], "osm")
            self.assertEqual(ramen["provenance"]["name"], "seed-sample")
            shilin = [r for r in data["restaurants"]
                      if r["name"] == "範例拉麵" and r["district"] == "士林區"]
            self.assertEqual(len(shilin), 1)
            self.assertEqual(len(shilin[0]["articles"]), 0)  # 文章不誤掛分店
            sushi = next(r for r in data["restaurants"] if r["name"] == "範例壽司")
            self.assertEqual(sushi["cuisine"], ["壽司", "日式"])

            queued = json.loads(queue.read_text(encoding="utf-8"))
            self.assertEqual(len(queued), 2)
            reasons = {q["reason"] for q in queued}
            self.assertEqual(reasons, {"below_threshold", "no_name_extracted"})


class TestBuildOutOfScope(unittest.TestCase):
    def test_outside_taipei_ptt_not_queued(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "restaurants.json"
            queue = Path(tmp) / "review-queue.json"
            feed = {
                "blog_articles": [],
                "ptt_posts": [
                    {"title": "[食記] 桃園市中壢區。Pairrrrrr Cafe", "source": "ptt",
                     "url": "https://www.ptt.cc/bbs/Food/example1.html"},
                    {"title": "[食記] 台北大安 濟南鮮湯包 總店 好吃合菜", "source": "ptt",
                     "url": "https://www.ptt.cc/bbs/Food/example2.html"},
                ],
            }
            result = build_module.build(
                ROOT / "data" / "seed.json", feed, out, queue,
                today=date(2026, 12, 14),
            )
            self.assertEqual(result["out_of_scope"], 1)
            queued = json.loads(queue.read_text(encoding="utf-8"))
            self.assertEqual(len(queued), 1)  # 只有台北那篇進佇列（seed 無此店）
            self.assertIn("濟南鮮湯包", queued[0]["item"]["title"])
            self.assertEqual(queued[0]["item"]["restaurant_name"], "濟南鮮湯包")
            self.assertEqual(queued[0]["item"]["district"], "大安區")


if __name__ == "__main__":
    unittest.main()
