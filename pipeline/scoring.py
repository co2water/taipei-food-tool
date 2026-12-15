"""自有評分：部落格食記 55% / PTT 推噓情緒 20% / 社群策展 25%。

Google 評分不入排行（條款限制保存），只在詳情頁 BYOK 即時顯示。
所有分數 0~1，缺訊號時權重重新正規化；完全無訊號回傳 None。
"""
from __future__ import annotations

import math
from datetime import date, datetime

WEIGHTS = {"blog": 0.55, "ptt": 0.20, "community": 0.25}
SPONSORED_FACTOR = 0.3
MIN_ARTICLES = 3  # 規格第 6 章：近一年食記合計未滿 3 篇不給分、不入榜
FRESHNESS_HALF_LIFE_DAYS = 180


def bayesian_rating(average, count, prior=0.6, prior_weight=20):
    """貝葉斯收縮：評論數少時往先驗拉，避免少量高分灌水。average 為 0~1。"""
    if average is None or not count:
        return None
    return (average * count + prior * prior_weight) / (count + prior_weight)


def freshness_decay(item_date, today=None, half_life_days=FRESHNESS_HALF_LIFE_DAYS):
    """新鮮度衰減：半衰期預設 180 天。item_date 可為 date 或 ISO 字串。"""
    if item_date is None:
        return 0.5
    if isinstance(item_date, str):
        try:
            item_date = datetime.fromisoformat(item_date).date()
        except ValueError:
            return 0.5
    today = today or date.today()
    age_days = max(0, (today - item_date).days)
    return math.pow(0.5, age_days / half_life_days)


def ptt_sentiment(push, boo):
    """推噓情緒 0~1，並以總量做貝葉斯收縮（量少時趨近 0.5）。"""
    total = (push or 0) + (boo or 0)
    if total == 0:
        return None
    raw = (push or 0) / total
    return bayesian_rating(raw, total, prior=0.5, prior_weight=10)


def blog_score(articles, today=None):
    """部落格食記分數：情緒 × 新鮮度 × 業配降權 的加權平均。

    article 需有 sentiment（0~1，可由 summarize 估計）、date、sponsored。
    """
    weighted, total_weight = 0.0, 0.0
    for article in articles or []:
        sentiment = article.get("sentiment")
        if sentiment is None:
            continue
        weight = freshness_decay(article.get("date"), today=today)
        if article.get("sponsored"):
            weight *= SPONSORED_FACTOR
        weighted += sentiment * weight
        total_weight += weight
    if total_weight == 0:
        return None
    return weighted / total_weight


def ptt_score(posts, today=None):
    weighted, total_weight = 0.0, 0.0
    for post in posts or []:
        sentiment = ptt_sentiment(post.get("push", 0), post.get("boo", 0))
        if sentiment is None:
            # 列表頁只有推文數時，用推文數粗估熱度情緒
            push_count = post.get("push_count")
            if push_count is None:
                continue
            sentiment = 0.5 + max(-0.4, min(0.4, push_count / 250))
        weight = freshness_decay(post.get("date"), today=today)
        weighted += sentiment * weight
        total_weight += weight
    if total_weight == 0:
        return None
    return weighted / total_weight


def composite_score(blog=None, ptt=None, community=None, weights=WEIGHTS):
    signals = {"blog": blog, "ptt": ptt, "community": community}
    available = {k: v for k, v in signals.items() if v is not None}
    if not available:
        return None
    total_weight = sum(weights[k] for k in available)
    return sum(available[k] * weights[k] for k in available) / total_weight


def score_restaurant(restaurant, today=None):
    """計算一家餐廳的完整分數 dict（overall 為 None 表示資料不足）。"""
    blog = blog_score(restaurant.get("articles"), today=today)
    ptt = ptt_score(restaurant.get("ptt_posts"), today=today)
    community = restaurant.get("community_score")
    overall = composite_score(blog=blog, ptt=ptt, community=community)
    posts = (restaurant.get("articles") or []) + (restaurant.get("ptt_posts") or [])
    # 同一作者對同一家店只計一篇，避免灌水
    samples = len({p.get("author") or p.get("url") for p in posts})

    def rnd(value):
        return round(value, 4) if value is not None else None
    return {
        "overall": rnd(overall),
        "blog": rnd(blog),
        "ptt": rnd(ptt),
        "community": rnd(community),
        "weights": WEIGHTS,
        "samples": samples,
        "ranked": overall is not None and samples >= MIN_ARTICLES,
        "computed_at": (today or date.today()).isoformat(),
    }
