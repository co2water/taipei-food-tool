import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import date
from pathlib import Path
from unittest import mock

from pipeline import build as build_module
from pipeline import summarize
from pipeline.collectors import osm as osm_collector

ROOT = Path(__file__).resolve().parent.parent
ARTICLE = {
    "title": "範例麻辣火鍋食記",
    "summary": "湯頭濃郁，鴨血新鮮好吃。每人約 NT$800，適合聚餐。",
    "url": "https://example.com/review-1",
    "date": "2026-12-01",
}
VALID = {
    "summary": "自寫摘要：麻辣火鍋湯頭濃郁，鴨血新鮮，適合聚餐，價格約八百元。",
    "pros": ["湯頭濃郁", "適合聚餐"],
    "cons": [],
    "signature_items": ["鴨血"],
    "price_mentions": [800],
    "sentiment": 0.8,
    "sponsored_suspected": False,
}


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


def openai_payload(content):
    return {"choices": [{"message": {"content": content}}]}


class TestLLMClients(unittest.TestCase):
    def test_openai_success_parse_and_request(self):
        captured = {}

        def opener(request, timeout=None):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse(openai_payload(json.dumps(VALID, ensure_ascii=False)))

        client = summarize.OpenAICompatibleClient(
            api_key="secret-test-key", model="test-model",
            base_url="https://example.invalid/v1", opener=opener,
            sleep=lambda _: None)
        summarizer = summarize.ArticleSummarizer(
            mode="llm", client=client, model="test-model")
        result = summarizer.summarize_article(dict(ARTICLE))
        self.assertEqual(result["summary_source"], "llm")
        self.assertEqual(result["signature_items"], ["鴨血"])
        self.assertEqual(result["sentiment"], 0.8)
        self.assertEqual(captured["url"],
                         "https://example.invalid/v1/chat/completions")
        self.assertEqual(captured["body"]["model"], "test-model")
        self.assertNotIn("secret-test-key", json.dumps(result, ensure_ascii=False))
        self.assertEqual(summarizer.stats["calls"], 1)
        self.assertEqual(summarizer.stats["fallbacks"], 0)

    def test_code_fence_json(self):
        content = "```json\n" + json.dumps(VALID, ensure_ascii=False) + "\n```"
        result = summarize.parse_llm_json(content, article=ARTICLE)
        self.assertEqual(result["price_mentions"], [800])

    def test_bad_json_falls_back(self):
        client = summarize.FixtureClient(
            {ARTICLE["url"]: "這不是 JSON"}, model="fixture")
        summarizer = summarize.ArticleSummarizer(
            mode="llm", client=client, model="fixture")
        result = summarizer.summarize_article(dict(ARTICLE))
        self.assertEqual(result["summary_source"], "extractive_fallback")
        self.assertEqual(result["summary_error"], "invalid_json")
        self.assertEqual(summarizer.stats["fallbacks"], 1)

    def test_429_retries_then_fallback(self):
        attempts = []

        def opener(request, timeout=None):
            attempts.append(1)
            raise urllib.error.HTTPError(
                request.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))

        client = summarize.OpenAICompatibleClient(
            api_key="secret-test-key", model="test-model", opener=opener,
            max_retries=2, sleep=lambda _: None)
        summarizer = summarize.ArticleSummarizer(
            mode="llm", client=client, model="test-model")
        result = summarizer.summarize_article(dict(ARTICLE))
        self.assertEqual(len(attempts), 3)  # 初次 + 2 次重試
        self.assertEqual(result["summary_source"], "extractive_fallback")
        self.assertEqual(result["summary_error"], "http_429")
        self.assertNotIn("secret-test-key", json.dumps(result, ensure_ascii=False))

    def test_ollama_request_format(self):
        captured = {}

        def opener(request, timeout=None):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse(
                {"message": {"content": json.dumps(VALID, ensure_ascii=False)}})

        client = summarize.OllamaClient(
            model="llama-test", host="http://localhost:11434/",
            opener=opener, sleep=lambda _: None)
        summarizer = summarize.ArticleSummarizer(
            mode="ollama", client=client, model="llama-test")
        result = summarizer.summarize_article(dict(ARTICLE))
        self.assertEqual(result["summary_source"], "ollama")
        self.assertEqual(captured["url"], "http://localhost:11434/api/chat")
        self.assertEqual(captured["body"]["model"], "llama-test")
        self.assertFalse(captured["body"]["stream"])
        self.assertEqual(captured["body"]["format"], "json")

    def test_prompt_constraints_and_truncation(self):
        article = dict(ARTICLE, summary="好" * 10000)
        messages = summarize.build_messages(article)
        joined = "\n".join(m["content"] for m in messages)
        self.assertIn("不得逐字", joined)
        self.assertIn("不得杜撰", joined)
        self.assertIn("sponsored_suspected", joined)
        self.assertLessEqual(joined.count("好"), summarize.MAX_EXCERPT_CHARS)


class TestCacheAndConfig(unittest.TestCase):
    def test_cache_hit_does_not_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = summarize.SummaryCache(tmp, enabled=True)
            client = summarize.FixtureClient(
                {ARTICLE["url"]: VALID}, model="fixture")
            first = summarize.ArticleSummarizer(
                mode="llm", client=client, model="fixture", cache=cache)
            result1 = first.summarize_article(dict(ARTICLE))
            self.assertEqual(client.calls, 1)
            self.assertNotIn("cached", result1)

            second = summarize.ArticleSummarizer(
                mode="llm", client=client, model="fixture", cache=cache)
            result2 = second.summarize_article(dict(ARTICLE))
            self.assertEqual(client.calls, 1)  # 命中快取不重打
            self.assertTrue(result2["cached"])
            self.assertEqual(second.stats["cache_hits"], 1)
            cache_text = "".join(
                p.read_text(encoding="utf-8") for p in Path(tmp).glob("*.json"))
            self.assertNotIn("湯頭濃郁，鴨血新鮮好吃。每人約", cache_text)

    def test_missing_key_or_model_errors(self):
        with self.assertRaises(summarize.SummaryConfigError):
            summarize.create_summarizer("llm", env={})
        with self.assertRaises(summarize.SummaryConfigError):
            summarize.create_summarizer(
                "llm", env={"LLM_API_KEY": "secret-test-key"})
        with self.assertRaises(summarize.SummaryConfigError):
            summarize.create_summarizer("ollama", env={})

    def test_cli_missing_key_errors_without_leaking(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL")}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(SystemExit) as ctx:
                build_module.main(["--sample", "--summarize", "llm"])
        self.assertEqual(ctx.exception.code, 2)

    def test_apply_sentiment_and_sponsored(self):
        article = dict(ARTICLE, sponsored=False, sentiment=0.5)
        result = summarize.normalize_llm_result(
            dict(VALID, sentiment=-0.5, sponsored_suspected=True),
            article=article)
        result["summary_source"] = "llm"
        summarize.ArticleSummarizer.apply_to_article(article, result)
        self.assertEqual(article["sentiment_llm"], -0.5)
        self.assertEqual(article["sentiment"], 0.25)  # 轉 0..1 供 scoring
        self.assertTrue(article["sponsored_suspected"])
        self.assertTrue(article["sponsored"])


class TestFixtureBuild(unittest.TestCase):
    def test_sample_build_with_llm_fixture_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            feed = build_module.load_json(ROOT / "data" / "sample-feed.json")
            osm_pois = osm_collector.parse_overpass_response(
                build_module.load_json(ROOT / "data" / "sample-osm.json"))
            fixture = summarize.load_llm_fixture(
                ROOT / "data" / "sample-llm-summaries.json")

            summarizer = summarize.create_summarizer(
                "llm", cache_dir=tmp / "cache", fixture=fixture)
            result = build_module.build(
                ROOT / "data" / "seed.json", feed, tmp / "out.json",
                tmp / "queue.json", today=date(2026, 12, 14),
                osm_pois=osm_pois, summarizer=summarizer)
            # 已對應部落格 3 篇 + PTT 3 篇才呼叫，未歸戶不付費
            self.assertEqual(result["summary_calls"], 6)
            self.assertEqual(result["summary_cache_hits"], 0)
            self.assertEqual(result["summary_fallbacks"], 0)

            data = json.loads((tmp / "out.json").read_text(encoding="utf-8"))
            self.assertEqual(data["meta"]["summary_mode"], "llm")
            hotpot = next(r for r in data["restaurants"]
                          if r["id"] == "sample-hotpot-daan")
            self.assertEqual(hotpot["summary"]["summary_source"], "llm")
            self.assertIn("鴨血", hotpot["summary"]["signature_items"])
            self.assertEqual(hotpot["articles"][0]["summary_source"], "llm")
            self.assertIsNotNone(hotpot["score"]["overall"])

            feed2 = build_module.load_json(ROOT / "data" / "sample-feed.json")
            osm_pois2 = osm_collector.parse_overpass_response(
                build_module.load_json(ROOT / "data" / "sample-osm.json"))
            summarizer2 = summarize.create_summarizer(
                "llm", cache_dir=tmp / "cache", fixture=fixture)
            result2 = build_module.build(
                ROOT / "data" / "seed.json", feed2, tmp / "out2.json",
                tmp / "queue2.json", today=date(2026, 12, 14),
                osm_pois=osm_pois2, summarizer=summarizer2)
            self.assertEqual(result2["summary_calls"], 0)
            self.assertEqual(result2["summary_cache_hits"], 6)


if __name__ == "__main__":
    unittest.main()
