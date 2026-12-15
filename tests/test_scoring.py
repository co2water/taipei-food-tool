import unittest
from datetime import date

from pipeline import scoring

TODAY = date(2026, 12, 14)


class TestScoring(unittest.TestCase):
    def test_bayesian_shrinkage(self):
        few = scoring.bayesian_rating(1.0, 2)
        many = scoring.bayesian_rating(1.0, 500)
        self.assertLess(few, many)
        self.assertIsNone(scoring.bayesian_rating(None, 10))

    def test_freshness_decay(self):
        self.assertAlmostEqual(scoring.freshness_decay(TODAY, today=TODAY), 1.0)
        old = scoring.freshness_decay("2025-12-14", today=TODAY)
        self.assertTrue(0.2 < old < 0.3)  # 約兩個半衰期

    def test_sponsored_downweighted(self):
        normal = [{"sentiment": 1.0, "date": "2026-12-01", "sponsored": False},
                  {"sentiment": 0.0, "date": "2026-12-01", "sponsored": False}]
        sponsored_high = [{"sentiment": 1.0, "date": "2026-12-01", "sponsored": True},
                          {"sentiment": 0.0, "date": "2026-12-01", "sponsored": False}]
        self.assertLess(scoring.blog_score(sponsored_high, today=TODAY),
                        scoring.blog_score(normal, today=TODAY))

    def test_ptt_sentiment(self):
        self.assertGreater(scoring.ptt_sentiment(90, 10), 0.8)
        self.assertLess(scoring.ptt_sentiment(5, 50), 0.3)
        self.assertIsNone(scoring.ptt_sentiment(0, 0))

    def test_composite_weights_renormalize(self):
        # 只有部落格訊號時，分數等於部落格分數
        self.assertAlmostEqual(scoring.composite_score(blog=0.8), 0.8)
        full = scoring.composite_score(blog=1.0, ptt=0.0, community=0.0)
        self.assertAlmostEqual(full, 0.55)
        self.assertIsNone(scoring.composite_score())

    def test_score_restaurant_no_data(self):
        result = scoring.score_restaurant({"articles": [], "ptt_posts": []}, today=TODAY)
        self.assertIsNone(result["overall"])


if __name__ == "__main__":
    unittest.main()
