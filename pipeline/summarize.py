"""零成本抽取式摘要 + 可選 LLM BYOK / 本機 Ollama 摘要。

預設不呼叫任何付費 API：以關鍵字、價格提及、優缺點規則擷取產生摘要。
選配 LLM 時只送文章標題與截斷節錄給使用者自己選的服務（或本機 Ollama），
產出自寫的結構化摘要；單篇失敗自動降級為抽取式，不中斷整批建置。
API key 只從環境變數讀取，絕不寫入檔案、快取、log 或錯誤訊息。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

DEFAULT_LLM_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OLLAMA_HOST = "http://localhost:11434"
MAX_TITLE_CHARS = 300
MAX_EXCERPT_CHARS = 4000
PROMPT_VERSION = "1"
SUMMARY_MODES = ("extractive", "llm", "ollama")

FOOD_KEYWORDS = [
    "牛肉麵", "火鍋", "燒肉", "壽司", "拉麵", "滷肉飯", "小籠包", "牛排",
    "義大利麵", "披薩", "咖哩", "炸雞", "甜點", "咖啡", "早午餐", "吃到飽",
    "居酒屋", "串燒", "麻辣", "海鮮", "素食", "手搖飲", "冰品", "麵包",
    "排隊", "訂位", "聚餐", "約會", "親子", "寵物友善", "停車", "捷運",
]
POSITIVE_WORDS = ["好吃", "美味", "推薦", "必點", "新鮮", "划算", "親切", "舒適", "回訪", "驚艷", "濃郁", "酥脆", "多汁"]
NEGATIVE_WORDS = ["難吃", "失望", "太貴", "態度差", "等太久", "排隊太久", "普通", "雷", "不會再來", "油膩", "太鹹", "服務差"]
SPONSORED_MARKERS = ["業配", "合作文", "邀約", "試吃邀請", "廠商提供", "本文為合作", "#ad", "sponsored"]

_PRICE_RE = re.compile(r"(?:NT\$|NTD|\$|新台幣)\s?([\d,]{2,6})|([\d,]{2,6})\s*元")


def extract_price_mentions(text):
    prices = []
    for match in _PRICE_RE.finditer(text or ""):
        raw = (match.group(1) or match.group(2) or "").replace(",", "")
        try:
            value = int(raw)
        except ValueError:
            continue
        if 10 <= value <= 100000:
            prices.append(value)
    return sorted(set(prices))


def extract_keywords(texts, top_n=8):
    counter = Counter()
    joined = "\n".join(texts or [])
    for keyword in FOOD_KEYWORDS:
        count = joined.count(keyword)
        if count:
            counter[keyword] = count
    return [word for word, _ in counter.most_common(top_n)]


def _sentences(text):
    parts = re.split(r"[。！？\n；;]", text or "")
    return [p.strip() for p in parts if len(p.strip()) >= 6]


def extract_pros_cons(texts, limit=3):
    pros, cons = [], []
    for text in texts or []:
        for sentence in _sentences(text):
            if any(word in sentence for word in POSITIVE_WORDS) and len(pros) < limit:
                if sentence not in pros:
                    pros.append(sentence[:80])
            elif any(word in sentence for word in NEGATIVE_WORDS) and len(cons) < limit:
                if sentence not in cons:
                    cons.append(sentence[:80])
    return pros, cons


def estimate_sentiment(text):
    """以正負詞計數粗估情緒 0~1；無訊號回傳 None。"""
    if not text:
        return None
    pos = sum(text.count(word) for word in POSITIVE_WORDS)
    neg = sum(text.count(word) for word in NEGATIVE_WORDS)
    if pos + neg == 0:
        return None
    return round(pos / (pos + neg), 4)


def detect_sponsored(text):
    lowered = (text or "").lower()
    return any(marker.lower() in lowered for marker in SPONSORED_MARKERS)


def extractive_summary(texts):
    """由多段文字（食記摘要/標題）產生結構化摘要 dict。"""
    texts = [t for t in (texts or []) if t]
    joined = "\n".join(texts)
    pros, cons = extract_pros_cons(texts)
    keywords = extract_keywords(texts)
    prices = extract_price_mentions(joined)
    if texts:
        headline = texts[0][:100]
    else:
        headline = "資料有限，尚無足夠食記可摘要。"
    return {
        "text": headline,
        "summary": headline,
        "keywords": keywords,
        "pros": pros,
        "cons": cons,
        "signature_items": [],
        "price_mentions": prices,
        "sentiment": None,
        "sponsored_suspected": detect_sponsored(joined),
        "method": "extractive",
        "summary_source": "extractive",
    }


class SummaryConfigError(ValueError):
    """LLM 摘要設定缺漏（缺 key/模型）；訊息只提環境變數名，不含值。"""


class SummaryBackendError(RuntimeError):
    """後端呼叫失敗；code 為已消毒的分類（http_429/timeout/...）。"""

    def __init__(self, code):
        self.code = code
        super().__init__(f"LLM 摘要後端失敗：{code}")


def article_title(article):
    return str((article or {}).get("title") or "")[:MAX_TITLE_CHARS]


def article_excerpt(article):
    """取文章節錄（excerpt/body/summary/content 任一）並截斷；不保存全文。"""
    article = article or {}
    for field in ("excerpt", "body", "summary", "content"):
        value = article.get(field)
        if value:
            return str(value)[:MAX_EXCERPT_CHARS]
    return ""


def _clean_str_list(value, limit=5, max_len=120):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    cleaned = []
    for item in value:
        text = str(item).strip()[:max_len]
        if text and text not in cleaned:
            cleaned.append(text)
        if len(cleaned) >= limit:
            break
    return cleaned


def _clean_price_mentions(value):
    prices = []
    if isinstance(value, (int, float)):
        value = [value]
    for item in value or []:
        if isinstance(item, (int, float)):
            prices.append(int(item))
        else:
            prices.extend(extract_price_mentions(str(item)))
    return sorted({p for p in prices if 10 <= p <= 100000})


def _clean_sentiment(value):
    """LLM sentiment 正規化為 -1..1；無法解析回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(max(-1.0, min(1.0, number)), 4)


def _clean_bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1", "是")
    return bool(value)


def normalize_llm_result(data, article=None):
    """驗證/正規化 LLM 結構化輸出；summary 空白視為無效（觸發降級）。"""
    if not isinstance(data, dict):
        raise ValueError("LLM 輸出不是 JSON 物件")
    summary = str(data.get("summary") or data.get("text") or "").strip()
    if not summary:
        raise ValueError("LLM 輸出缺少 summary")
    signature = _clean_str_list(data.get("signature_items"), limit=8, max_len=60)
    keywords = _clean_str_list(data.get("keywords"), limit=8, max_len=30)
    if not keywords and article is not None:
        keywords = extract_keywords([article_title(article), article_excerpt(article)])
    for item in signature:
        if item not in keywords:
            keywords.append(item)
    return {
        "summary": summary[:500],
        "text": summary[:500],
        "keywords": keywords[:8],
        "pros": _clean_str_list(data.get("pros")),
        "cons": _clean_str_list(data.get("cons")),
        "signature_items": signature,
        "price_mentions": _clean_price_mentions(data.get("price_mentions")),
        "sentiment": _clean_sentiment(data.get("sentiment")),
        "sponsored_suspected": _clean_bool(data.get("sponsored_suspected")),
        "method": "llm",
        "summary_source": "llm",
    }


def parse_llm_json(content, article=None):
    """解析 LLM 回傳文字中的 JSON（容忍 code fence 與前後雜訊）。"""
    if isinstance(content, dict):
        return normalize_llm_result(content, article=article)
    text = str(content or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM 輸出找不到 JSON 物件")
    return normalize_llm_result(json.loads(text[start:end + 1]), article=article)


def build_messages(article):
    """組 prompt：只給標題+截斷節錄，要求自寫、不抄襲、不杜撰。"""
    system = (
        "你是餐廳食記摘要助手。只根據使用者提供的標題與節錄作答，"
        "用繁體中文自寫摘要，不得逐字或近乎逐字複製原文句子，"
        "不得杜撰未提及的菜色、價格或評價；資訊不足的欄位留空陣列或 null。"
        "若節錄有業配、合作、邀約、廠商提供等跡象，將 sponsored_suspected 設為 true。"
        "只輸出一個 JSON 物件，不要加說明或 code fence。"
    )
    user = (
        "請輸出 JSON，欄位如下：\n"
        '{"summary": "自寫 80-150 字繁體中文摘要", '
        '"pros": ["優點"], "cons": ["缺點或注意事項"], '
        '"signature_items": ["節錄明確提及的招牌品項"], '
        '"price_mentions": [節錄明確提及的新台幣金額數字], '
        '"sentiment": -1到1之間的整體情緒（-1最負面、1最正面，無法判斷填 null）, '
        '"sponsored_suspected": true或false}\n\n'
        f"標題：{article_title(article)}\n"
        f"節錄：{article_excerpt(article)}"
    )
    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def extractive_article_summary(article, source="extractive"):
    """單篇文章的抽取式結構化摘要（預設模式與 LLM 失敗降級共用）。"""
    title, excerpt = article_title(article), article_excerpt(article)
    base = extractive_summary([t for t in (title, excerpt) if t])
    summary = (excerpt or title or "資料有限，尚無足夠食記可摘要。")[:200]
    sentiment_01 = estimate_sentiment(f"{title} {excerpt}")
    base.update({
        "summary": summary,
        "text": summary,
        "sentiment": (round(sentiment_01 * 2 - 1, 4)
                      if sentiment_01 is not None else None),
        "sponsored_suspected": detect_sponsored(f"{title} {excerpt}"),
        "method": "extractive",
        "summary_source": source,
    })
    return base


def aggregate_article_summaries(items):
    """把多篇已摘要文章聚合成餐廳層級摘要（保留 summary_source 標示）。"""
    details = [i["summary_detail"] for i in items or []
               if isinstance(i.get("summary_detail"), dict)]
    if not details:
        texts = [i.get("summary") or i.get("title", "") for i in items or []]
        return extractive_summary([t for t in texts if t])
    sources = {d.get("summary_source", "extractive") for d in details}
    if len(sources) == 1:
        source = next(iter(sources))
    elif sources & {"llm", "ollama"}:
        source = "mixed"
    else:
        source = "extractive_fallback" if "extractive_fallback" in sources else "extractive"

    def union(field, limit=5):
        merged = []
        for detail in details:
            for value in detail.get(field) or []:
                if value not in merged:
                    merged.append(value)
        return merged[:limit]

    summaries = []
    for detail in details:
        text = str(detail.get("summary") or "").strip()
        if text and text not in summaries:
            summaries.append(text)
    sentiments = [d["sentiment"] for d in details if d.get("sentiment") is not None]
    keywords = union("keywords", limit=8)
    for item in union("signature_items", limit=8):
        if item not in keywords:
            keywords.append(item)
    text = " ".join(summaries[:2])[:400] or "資料有限，尚無足夠食記可摘要。"
    return {
        "summary": text,
        "text": text,
        "keywords": keywords[:8],
        "pros": union("pros"),
        "cons": union("cons"),
        "signature_items": union("signature_items", limit=8),
        "price_mentions": sorted({p for d in details
                                   for p in d.get("price_mentions") or []}),
        "sentiment": (round(sum(sentiments) / len(sentiments), 4)
                      if sentiments else None),
        "sponsored_suspected": any(d.get("sponsored_suspected") for d in details),
        "method": "llm" if source in ("llm", "ollama", "mixed") else "extractive",
        "summary_source": source,
    }


class SummaryCache:
    """本機 JSON 快取：key = 文章 URL + 內容 hash + 模型名（+後端/prompt 版）。

    快取檔只存摘要結果與 URL/模型等 metadata，不存節錄全文、不存 key。
    """

    def __init__(self, cache_dir, enabled=True):
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.enabled = bool(enabled and self.cache_dir)

    def cache_key(self, article, model, backend):
        content = f"{article_title(article)}\n{article_excerpt(article)}"
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        material = json.dumps(
            [str((article or {}).get("url") or ""), content_hash,
             str(model or ""), str(backend or ""), PROMPT_VERSION],
            ensure_ascii=False)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _path(self, key):
        return self.cache_dir / f"{key}.json"

    def get(self, article, model, backend):
        if not self.enabled:
            return None
        try:
            payload = json.loads(self._path(
                self.cache_key(article, model, backend)).read_text(encoding="utf-8"))
            result = normalize_llm_result(payload["result"], article=article)
        except Exception:
            return None  # 缺檔/損壞/格式不符一律視為 miss，不中斷建置
        result["summary_source"] = payload.get("backend") or backend
        result["method"] = "llm"
        result["model"] = model
        result["cached"] = True
        return result

    def put(self, article, model, backend, result):
        if not self.enabled:
            return
        key = self.cache_key(article, model, backend)
        payload = {
            "cache_key": key,
            "url": str((article or {}).get("url") or ""),
            "model": model,
            "backend": backend,
            "prompt_version": PROMPT_VERSION,
            "result": {k: v for k, v in result.items() if k != "cached"},
        }
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._path(key).with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            tmp.replace(self._path(key))
        except OSError:
            pass  # 快取寫入失敗不影響建置結果


class _HttpJsonClient:
    """urllib JSON POST 共用邏輯：逾時/429/5xx 有限重試，錯誤訊息消毒。"""

    def __init__(self, timeout=60, max_retries=2, sleep=time.sleep, opener=None):
        self.timeout = timeout
        self.max_retries = max_retries
        self.sleep = sleep
        self.opener = opener or urllib.request.urlopen
        self.calls = 0

    def _post_json(self, url, payload, headers):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        for attempt in range(self.max_retries + 1):
            request = urllib.request.Request(
                url, data=body, method="POST",
                headers={"Content-Type": "application/json", **headers})
            self.calls += 1
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    raw = response.read().decode("utf-8")
                return json.loads(raw)
            except urllib.error.HTTPError as err:
                code = err.code
                if code == 429 or 500 <= code < 600:
                    if attempt < self.max_retries:
                        self.sleep(self._retry_delay(err, attempt))
                        continue
                raise SummaryBackendError(f"http_{code}") from None
            except (urllib.error.URLError, TimeoutError, OSError) as err:
                if attempt < self.max_retries:
                    self.sleep(min(2 ** attempt, 8))
                    continue
                reason = getattr(err, "reason", err)
                code = ("timeout" if isinstance(reason, (TimeoutError,))
                        or "timed out" in str(reason).lower() else "network")
                raise SummaryBackendError(code) from None
            except (ValueError, UnicodeDecodeError):
                raise SummaryBackendError("invalid_response") from None
        raise SummaryBackendError("network")  # pragma: no cover

    @staticmethod
    def _retry_delay(err, attempt):
        headers = getattr(err, "headers", None) or getattr(err, "hdrs", None)
        retry_after = headers.get("Retry-After") if headers else None
        try:
            return max(0.0, min(float(retry_after), 30.0))
        except (TypeError, ValueError):
            return min(2 ** attempt, 8)


class OpenAICompatibleClient(_HttpJsonClient):
    """OpenAI-compatible Chat Completions（OpenAI/Gemini 相容端點/其他服務）。"""

    def __init__(self, api_key, model, base_url=DEFAULT_LLM_BASE_URL, **kwargs):
        super().__init__(**kwargs)
        self.api_key = api_key
        self.model = model
        base = (base_url or DEFAULT_LLM_BASE_URL).rstrip("/")
        self.url = base if base.endswith("/chat/completions") \
            else f"{base}/chat/completions"

    def complete(self, messages, article=None):
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 800,
        }
        data = self._post_json(
            self.url, payload, {"Authorization": f"Bearer {self.api_key}"})
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise SummaryBackendError("invalid_response") from None
        if isinstance(content, list):  # 部分相容服務回傳 content parts
            content = "".join(
                str(part.get("text", "")) for part in content
                if isinstance(part, dict))
        return content


class OllamaClient(_HttpJsonClient):
    """本機 Ollama /api/chat（無 key、免費；節錄只送到本機服務）。"""

    def __init__(self, model, host=DEFAULT_OLLAMA_HOST, **kwargs):
        super().__init__(**kwargs)
        self.model = model
        self.url = f"{(host or DEFAULT_OLLAMA_HOST).rstrip('/')}/api/chat"

    def complete(self, messages, article=None):
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2},
        }
        data = self._post_json(self.url, payload, {})
        try:
            return data["message"]["content"]
        except (KeyError, TypeError):
            raise SummaryBackendError("invalid_response") from None


class FixtureClient:
    """離線示範 client：依文章 URL 回 fixture 內容，不發網路請求。"""

    def __init__(self, responses, model="fixture"):
        self.responses = responses or {}
        self.model = model
        self.calls = 0

    def complete(self, messages, article=None):
        self.calls += 1
        url = str((article or {}).get("url") or "")
        if url not in self.responses:
            raise SummaryBackendError("fixture_missing")
        value = self.responses[url]
        if isinstance(value, dict) and "__error__" in value:
            raise SummaryBackendError(str(value["__error__"]))
        return value if isinstance(value, str) else json.dumps(
            value, ensure_ascii=False)


class ArticleSummarizer:
    """逐篇摘要器：extractive 預設；llm/ollama 失敗逐篇降級並統計。"""

    def __init__(self, mode="extractive", client=None, model=None, cache=None):
        if mode not in SUMMARY_MODES:
            raise SummaryConfigError(
                f"--summarize 僅支援 {', '.join(SUMMARY_MODES)}")
        self.mode = mode
        self.client = client
        self.model = model or getattr(client, "model", None)
        self.cache = cache
        self.stats = {"calls": 0, "cache_hits": 0, "fallbacks": 0,
                      "summarized": 0}

    def summarize_article(self, article):
        if self.mode == "extractive" or self.client is None:
            self.stats["summarized"] += 1
            return extractive_article_summary(article)
        if self.cache is not None:
            cached = self.cache.get(article, self.model, self.mode)
            if cached is not None:
                self.stats["cache_hits"] += 1
                self.stats["summarized"] += 1
                return cached
        try:
            content = self.client.complete(build_messages(article), article=article)
            result = parse_llm_json(content, article=article)
            result["summary_source"] = self.mode
            result["method"] = "llm"
            result["model"] = self.model
            if self.cache is not None:
                self.cache.put(article, self.model, self.mode, result)
        except Exception as err:  # 單篇失敗絕不中斷整批建置
            result = extractive_article_summary(
                article, source="extractive_fallback")
            result["summary_error"] = getattr(err, "code", "invalid_json")
            self.stats["fallbacks"] += 1
        finally:
            self.stats["calls"] = getattr(self.client, "calls", self.stats["calls"])
        self.stats["summarized"] += 1
        return result

    def summarize_articles(self, articles):
        return [self.summarize_article(article) for article in articles or []]

    @staticmethod
    def apply_to_article(article, result):
        """把結構化摘要寫回文章：sentiment 轉 0..1 供既有 scoring 使用。"""
        article["summary"] = result["summary"]
        article["summary_detail"] = result
        article["summary_source"] = result["summary_source"]
        article["sponsored_suspected"] = bool(result.get("sponsored_suspected"))
        if article["sponsored_suspected"]:
            article["sponsored"] = True  # 疑似業配同樣在評分降權
        if result.get("sentiment") is not None:
            article["sentiment_llm"] = result["sentiment"]  # -1..1 原始值
            article["sentiment"] = round((result["sentiment"] + 1) / 2, 4)
            article["sentiment_source"] = result["summary_source"]
        return article


def load_llm_fixture(path):
    """讀離線 fixture：{model, responses:{url: 結構化結果或字串}} 或直接 mapping。"""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict) and "responses" in data:
        return data.get("model") or "fixture", data.get("responses") or {}
    return "fixture", data if isinstance(data, dict) else {}


def create_summarizer(mode="extractive", env=None, cache_dir=None,
                      use_cache=True, fixture=None, opener=None,
                      sleep=time.sleep):
    """依 mode 建摘要器；llm 缺 key/模型、ollama 缺模型時明確報錯。"""
    if mode not in SUMMARY_MODES:
        raise SummaryConfigError(f"--summarize 僅支援 {', '.join(SUMMARY_MODES)}")
    env = os.environ if env is None else env
    if mode == "extractive" and fixture is None:
        return ArticleSummarizer(mode="extractive")
    cache = SummaryCache(cache_dir, enabled=use_cache) if cache_dir else None
    if fixture is not None:
        model, responses = fixture
        client = FixtureClient(responses, model=model)
        return ArticleSummarizer(mode=mode if mode != "extractive" else "llm",
                                 client=client, model=model, cache=cache)
    if mode == "llm":
        missing = [name for name in ("LLM_API_KEY", "LLM_MODEL")
                   if not str(env.get(name) or "").strip()]
        if missing:
            raise SummaryConfigError(
                "--summarize llm 為 BYOK，缺少環境變數："
                + "、".join(missing)
                + "。請設定後再跑，或改用 --summarize extractive / ollama /"
                  " --llm-fixture 離線示範。")
        client = OpenAICompatibleClient(
            api_key=str(env["LLM_API_KEY"]).strip(),
            model=str(env["LLM_MODEL"]).strip(),
            base_url=str(env.get("LLM_BASE_URL") or DEFAULT_LLM_BASE_URL).strip(),
            opener=opener, sleep=sleep)
        return ArticleSummarizer(mode="llm", client=client,
                                 model=client.model, cache=cache)
    # ollama
    model = str(env.get("OLLAMA_MODEL") or "").strip()
    if not model:
        raise SummaryConfigError(
            "--summarize ollama 缺少環境變數 OLLAMA_MODEL"
            "（例如 export OLLAMA_MODEL=llama3.1）；"
            "OLLAMA_HOST 未設定時預設 http://localhost:11434。")
    client = OllamaClient(
        model=model,
        host=str(env.get("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST).strip(),
        opener=opener, sleep=sleep)
    return ArticleSummarizer(mode="ollama", client=client,
                             model=model, cache=cache)


class LLMSummarizer:
    """相容舊介面：預設關閉回抽取式；啟用時委派 ArticleSummarizer。"""

    def __init__(self, enabled=False, provider=None, model=None, endpoint=None,
                 api_key=None, client=None, cache=None):
        self.enabled = enabled
        self.provider = provider
        self.model = model
        self.endpoint = endpoint
        self._summarizer = None
        if client is not None:
            mode = provider if provider in ("llm", "ollama") else "llm"
            self._summarizer = ArticleSummarizer(
                mode=mode, client=client, model=model, cache=cache)
            self.enabled = True
        elif enabled:
            env = {}
            if provider == "ollama":
                env = {"OLLAMA_MODEL": model or "", "OLLAMA_HOST": endpoint or ""}
                self._summarizer = create_summarizer("ollama", env=env)
            else:
                env = {"LLM_API_KEY": api_key or "", "LLM_MODEL": model or "",
                       "LLM_BASE_URL": endpoint or DEFAULT_LLM_BASE_URL}
                self._summarizer = create_summarizer("llm", env=env)

    def summarize_article(self, article):
        if not self.enabled or self._summarizer is None:
            return extractive_article_summary(article)
        return self._summarizer.summarize_article(article)

    def summarize(self, texts):
        texts = [t for t in (texts or []) if t]
        if not self.enabled or self._summarizer is None:
            return extractive_summary(texts)
        article = {"title": texts[0] if texts else "",
                   "summary": "\n".join(texts[1:])}
        return self._summarizer.summarize_article(article)
