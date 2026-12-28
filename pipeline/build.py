"""建置 CLI：seed + OSM 合併 + 文章店名抽取/對應 -> site/data/restaurants.json。

離線範例（不發任何網路請求，含 OSM 合併與店名抽取示範）：
    python3 -m pipeline.build --sample

真實網站（OSM 各城市 + PTT 近一年，帶快取）：
    python3 -m pipeline.build --live

正式收集（需自行確認各來源條款與頻率）：
    python3 -m pipeline.build --fetch-osm --fetch-ptt --rss-url <部落格RSS>
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

if __package__ in (None, ""):  # 允許 python3 pipeline/build.py 直接執行
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from pipeline import (cities, doors, extract, geo, locate, matching, merge, michelin, placeid, places, prices,
                          recommend, scoring, summarize, tidy)
else:
    from . import (cities, doors, extract, geo, locate, matching, merge, michelin, placeid, places, prices, recommend,
                   scoring, summarize, tidy)

ROOT = Path(__file__).resolve().parent.parent
BLOG_THRESHOLD = 0.85
PTT_THRESHOLD = 0.93  # PTT 店名常為簡稱，門檻更嚴


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def enrich_articles(articles):
    for article in articles:
        text = f"{article.get('title', '')} {article.get('summary', '')}"
        if article.get("sentiment") is None:
            article["sentiment"] = summarize.estimate_sentiment(text)
        if "sponsored" not in article:
            article["sponsored"] = summarize.detect_sponsored(text)
    return articles


def _no_name_queue(items, threshold):
    return [{
        "item": item,
        "best_candidate_id": None,
        "best_candidate_name": None,
        "confidence": 0.0,
        "threshold": threshold,
        "reason": "no_name_extracted",
    } for item in items]


def _locate(items, locator):
    """用 locate.Locator 配對；回傳 (matched, queue)，格式同 matching.match_items。"""
    matched, queue = [], []
    for item in items:
        restaurant, confidence, rule = locator.find(item)
        if restaurant is not None:
            matched.append(({**item, "match_rule": rule}, restaurant, confidence))
        else:
            queue.append({"item": item, "best_candidate_id": None, "best_candidate_name": None,
                          "confidence": confidence, "threshold": BLOG_THRESHOLD, "reason": rule})
    return matched, queue


def build(seed_path, feed, out_path, queue_path, today=None, osm_pois=None,
          max_distance_m=merge.DEFAULT_MAX_DISTANCE_M, place_id_search=None,
          summarizer=None, live_meta=None):
    """live_meta 非 None 表示真實建置：補行政區與菜系、用 OSM 編號當 id、輸出精簡檔。"""
    seed = load_json(seed_path)
    restaurants = seed["restaurants"] if isinstance(seed, dict) else seed

    # OSM POI 合併去重（seed 策展欄位優先，OSM 補缺漏並記錄 provenance）
    merge_report = {"merged": [], "added": [], "possible_duplicates": []}
    if osm_pois:
        restaurants, merge_report = merge.merge_restaurants(
            restaurants, osm_pois, max_distance_m=max_distance_m
        )
    for restaurant in restaurants:
        restaurant.setdefault("articles", [])
        restaurant.setdefault("ptt_posts", [])

    if live_meta is not None:
        tidy.prepare(restaurants, geo.DistrictLocator.load())
        guide = michelin.load()
        michelin_report = michelin.apply(restaurants, guide)

    # Place ID 對應（選配）：只寫入 place_id + 信心/來源/日期，
    # Google 候選欄位僅記憶體評分，不進輸出與佇列（見 pipeline/placeid.py）
    place_id_report = {"mapped": 0, "skipped": 0, "queued": 0, "searches": 0}
    place_id_queue = []
    if place_id_search is not None:
        place_id_report, place_id_queue = placeid.map_place_ids(
            restaurants, place_id_search, today=today)

    # 帶 scope 的是 collectors/blogs.py 已判定過地點的文章，走店名＋地點佐證的配對
    for article in feed.get("blog_articles", []):  # 標題寫明漲價的，不用內文裡的舊價
        article["price"] = prices.raised(article.get("title")) or article.get("price")
    located = [a for a in feed.get("blog_articles", [])
               if "scope" in a and extract.is_food_post(a.get("title"))]
    blog_items = enrich_articles([a for a in feed.get("blog_articles", [])
                                  if "scope" not in a])
    ptt_items = list(feed.get("ptt_posts", []))

    # 店名抽取：已帶 restaurant_name 者走既有路徑；抽不到進審核佇列不亂猜
    extracted_blog, no_name_blog = extract.attach_extraction(blog_items)
    extracted_ptt, no_name_ptt = extract.attach_extraction(ptt_items)
    for item in ptt_items:
        price = prices.extract(item.get("title"), "")  # PTT 只有標題
        if price:
            item["price"] = price
        if not item.get("district"):
            found = locate.district_in_title(item.get("title"))
            if found:
                item["district"] = found
    for item in ptt_items + blog_items:  # 「台北 宜蘭羅東肉羹」：標題寫明在台北，羅東只是料理名的一部分
        city, scope = cities.city_of(item.get("district")), item.get("scope")
        if (city and scope in cities.CITIES and city != scope
                and {city, scope} != {"taipei", "new_taipei"}):  # 外圍的店常標「台北美食」，仍以區為準
            item["district"] = None
    # 涵蓋城市以外（PTT Food 版多數食記在外縣市／國外）不對應、不進佇列，只計數
    out_of_scope = [i for i in blog_items + ptt_items if i.get("scope") == "outside"]
    blog_items = [i for i in blog_items if i.get("scope") != "outside"]
    ptt_items = [i for i in ptt_items if i.get("scope") != "outside"]
    no_name_blog = [i for i in no_name_blog if i.get("scope") != "outside"]
    no_name_ptt = [i for i in no_name_ptt if i.get("scope") != "outside"]
    named_blog = [i for i in blog_items if i.get("restaurant_name")]
    named_ptt = [i for i in ptt_items if i.get("restaurant_name")]

    matched_blog, queue_blog = matching.match_items(named_blog, restaurants, BLOG_THRESHOLD)
    matched_ptt, queue_ptt = matching.match_items(named_ptt, restaurants, PTT_THRESHOLD)
    if live_meta is not None:
        locator = locate.Locator(restaurants, recommend.load()["districts"])
        in_scope = [a for a in located if a["scope"] in cities.CITIES]
        out_of_scope += [a for a in located if a["scope"] == "outside"]
        # 懶人包一篇寫很多家，不歸給任何一家，只列在最新食記
        found, missed = _locate([a for a in in_scope if not a.get("roundup")], locator)
        matched_blog += found
        queue_blog += missed
        blog_items += in_scope
        # PTT 標題猜店名沒對到的，再反過來用現有店名找一次
        found, _ = _locate([q["item"] for q in queue_ptt] + no_name_ptt, locator)
        matched_ptt += found
        done = {item["url"] for item, _r, _s in found}
        queue_ptt = [q for q in queue_ptt if q["item"]["url"] not in done]
        no_name_ptt = [i for i in no_name_ptt if i["url"] not in done]
    queue_blog += _no_name_queue(no_name_blog, BLOG_THRESHOLD)
    queue_ptt += _no_name_queue(no_name_ptt, PTT_THRESHOLD)

    for item, restaurant, score in matched_blog:
        restaurant["articles"].append({**item, "match_confidence": score})
    for item, restaurant, score in matched_ptt:
        restaurant["ptt_posts"].append({**item, "match_confidence": score})

    # LLM/Ollama 摘要（選配）：只摘要已對應文章，避免為未歸戶內容付費；
    # 逐篇失敗自動降級抽取式，sentiment/sponsored 寫回後再評分。
    summary_mode = getattr(summarizer, "mode", "extractive") or "extractive"
    if summarizer is not None and summary_mode != "extractive":
        for restaurant in restaurants:
            for item in restaurant["articles"] + restaurant["ptt_posts"]:
                result = summarizer.summarize_article(item)
                summarizer.apply_to_article(item, result)
    summary_stats = dict(getattr(summarizer, "stats", {}) or {})
    summary_stats.setdefault("calls", 0)
    summary_stats.setdefault("cache_hits", 0)
    summary_stats.setdefault("fallbacks", 0)

    for restaurant in restaurants:
        items = restaurant["articles"] + restaurant["ptt_posts"]
        texts = [a.get("summary") or a.get("title", "") for a in items]
        if live_meta is not None:  # 列表頁只有標題；拿標題當摘要沒有意義
            texts = [a["summary"] for a in items if a.get("summary")]
        if not texts:
            restaurant["summary"] = None
        elif summary_mode != "extractive":
            restaurant["summary"] = summarize.aggregate_article_summaries(items)
        else:
            restaurant["summary"] = summarize.extractive_summary(texts)
            restaurant["summary"]["sponsored_suspected"] = any(
                item.get("sponsored") for item in items)
        restaurant["score"] = scoring.score_restaurant(restaurant, today=today)
        restaurant["price"] = prices.for_restaurant(restaurant)

    output = {
        "meta": {
            "generated_at": (today or date.today()).isoformat(),
            "count": len(restaurants),
            "osm_merged": len(merge_report["merged"]),
            "osm_added": len(merge_report["added"]),
            "out_of_scope_articles": len(out_of_scope),
            "place_id_mapped": place_id_report["mapped"],
            "place_id_queued": place_id_report["queued"],
            "summary_mode": summary_mode,
            "summary_calls": summary_stats["calls"],
            "summary_cache_hits": summary_stats["cache_hits"],
            "summary_fallbacks": summary_stats["fallbacks"],
            "note": "Google 評分不在此檔（BYOK 即時抓取）；文章僅存標題/連結/自寫摘要。"
                    "OSM 資料採 ODbL，須標註來源。",
        },
        "restaurants": restaurants,
    }
    indent = 2
    if live_meta is not None:
        output["meta"].update(live_meta)
        output["meta"]["michelin"] = {"year": guide["meta"]["year"], **michelin_report}
        output["meta"]["matched_ptt"] = len(matched_ptt)
        output["meta"]["matched_blog"] = len(matched_blog)
        output["meta"]["cities"] = {c["name"]: list(c["districts"]) for c in cities.CITIES.values()}
        # 正式寫法不是「市名＋區名」的：台中大安區 -> 台中市大安區、竹北市 -> 新竹縣竹北市
        output["meta"]["official_names"] = {
            d: cities.official(d) for c in cities.CITIES.values() for d in c["districts"]
            if cities.official(d) != c["name"] + d}
        linked = {i["url"]: r["id"] for i, r, _ in matched_ptt + matched_blog}
        for item in ptt_items + blog_items:  # 文章屬於哪個市：先看區，再看標題判定
            city = cities.city_of(item.get("district")) or item.get("scope")
            if city in cities.CITIES:
                item["city"] = cities.city_name(city)
        # 還沒對應到店家的食記也列出來，讀者仍可點原文
        output["latest_posts"] = [
            {**tidy.compact_post(i), **({"restaurant_id": linked[i["url"]]}
                                        if i["url"] in linked else {})}
            for i in sorted(ptt_items + blog_items, key=lambda i: i.get("date") or "", reverse=True)]
        output["restaurants"] = [tidy.compact(r) for r in restaurants]
        phones = {i["url"]: i["phone"] for i in ptt_items + blog_items if i.get("phone")}
        listed = places.add(output, recommend.load()["districts"], doors.load()["points"], phones)
        output["recommendations"] = recommend.build(output, listed)
        for city, areas in output["recommendations"].items():
            short = [f"{d} {len(picks)}" for d, picks in areas.items() if len(picks) < recommend.PER_DISTRICT]
            if short:
                print(f"各區推薦：{city}未滿 {recommend.PER_DISTRICT} 家的區：{'、'.join(short)}", file=sys.stderr)
        indent = None
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=indent,
                                   separators=None if indent else (",", ":")), encoding="utf-8")

    queue = queue_blog + queue_ptt + place_id_queue
    queue_path = Path(queue_path)
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    queue_path.write_text(json.dumps(queue, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "restaurants": len(restaurants),
        "matched_blog": len(matched_blog),
        "matched_ptt": len(matched_ptt),
        "queued": len(queue),
        "extracted_blog": extracted_blog,
        "extracted_ptt": extracted_ptt,
        "osm_merged": len(merge_report["merged"]),
        "osm_added": len(merge_report["added"]),
        "out_of_scope": len(out_of_scope),
        "place_id_mapped": place_id_report["mapped"],
        "place_id_skipped": place_id_report["skipped"],
        "place_id_queued": place_id_report["queued"],
        "place_id_searches": place_id_report["searches"],
        "summary_mode": summary_mode,
        "summary_calls": summary_stats["calls"],
        "summary_cache_hits": summary_stats["cache_hits"],
        "summary_fallbacks": summary_stats["fallbacks"],
        "merge_report": merge_report,
    }


def collect_live(args):
    """正式收集（選配）：OSM POI、PTT 最新一頁、部落格 RSS。回傳 (feed, osm_pois)。"""
    if __package__ in (None, ""):
        from pipeline.collectors import osm, ptt, rss
    else:
        from .collectors import osm, ptt, rss  # 延遲載入，離線模式不需網路模組

    feed = {"blog_articles": [], "ptt_posts": []}
    osm_pois = []
    if args.fetch_osm:
        osm_pois = osm.fetch_osm_restaurants()
        print(f"OSM 取得 {len(osm_pois)} 家 POI，將與 seed 合併去重")
    if args.fetch_ptt:
        # Food 版最新頁多為外縣市／國外食記（2026-12-14 實測兩頁 19 篇食記僅 2 篇台北），
        # 改用看板搜尋「台北」取一頁，再由 build 的範圍判定濾掉誤命中
        posts = ptt.fetch_board_search("台北")
        reviews = [p for p in posts if p["is_review"]]
        print(f"PTT Food 搜尋「台北」{len(posts)} 篇，其中食記類 {len(reviews)} 篇")
        feed["ptt_posts"] = reviews
    for url in args.rss_url or []:
        items = rss.recent_items(rss.fetch_feed(url))
        print(f"RSS {url} 近一年 {len(items)} 篇")
        feed["blog_articles"].extend(items)
    return feed, osm_pois


def main(argv=None):
    parser = argparse.ArgumentParser(description="餐廳評論整合：資料建置")
    parser.add_argument("--sample", action="store_true", help="用範例資料離線建置（不發網路請求）")
    parser.add_argument("--live", action="store_true",
                        help="真實建置：OSM 各城市 + PTT 近一年，帶快取與失敗沿用上一版")
    parser.add_argument("--seed", default=str(ROOT / "data" / "seed.json"))
    parser.add_argument("--feed", default=str(ROOT / "data" / "sample-feed.json"))
    parser.add_argument("--osm-fixture", default=str(ROOT / "data" / "sample-osm.json"),
                        help="--sample 時的離線 OSM/Overpass fixture")
    parser.add_argument("--out", default=str(ROOT / "site" / "data" / "restaurants.json"))
    parser.add_argument("--queue", default=str(ROOT / "data" / "review-queue.json"))
    parser.add_argument("--fetch-osm", action="store_true", help="呼叫 Overpass 抓台北餐廳 POI 並合併")
    parser.add_argument("--fetch-ptt", action="store_true",
                        help="抓 PTT Food 看板搜尋「台北」一頁（最新頁多為非台北食記）")
    parser.add_argument("--local-blogs", metavar="FILE",
                        help="pipeline.local_blogs 在自己電腦上收集的結果檔，給連不到那些部落格的主機用")
    parser.add_argument("--rss-url", action="append", help="部落格 RSS/Atom 網址（可重複）")
    parser.add_argument("--map-place-ids", action="store_true",
                        help="為尚無 place_id 的餐廳做 Google Place ID 對應（BYOK，"
                             "key 讀環境變數 GOOGLE_PLACES_API_KEY；每家一次 Text Search）")
    parser.add_argument("--place-id-fixture",
                        help="離線示範 Place ID 對應的 fixture 檔（不發網路請求）")
    parser.add_argument("--max-distance-m", type=float,
                        default=merge.DEFAULT_MAX_DISTANCE_M,
                        help="OSM 合併判定同店的最大座標距離（公尺，預設 150）")
    parser.add_argument("--summarize", choices=summarize.SUMMARY_MODES,
                        default="extractive",
                        help="摘要模式：extractive 零成本預設；llm 為 OpenAI-compatible"
                             " BYOK（LLM_API_KEY/LLM_MODEL，LLM_BASE_URL 可選）；"
                             "ollama 為本機 Ollama（OLLAMA_MODEL，OLLAMA_HOST 可選）")
    parser.add_argument("--llm-fixture",
                        help="離線示範 LLM 摘要的 fixture 檔（不發網路請求；"
                             "未指定 --summarize 時視為 llm）")
    parser.add_argument("--cache-dir", default=str(ROOT / "data" / ".cache"),
                        help="LLM 摘要本機快取目錄（預設 data/.cache）")
    parser.add_argument("--no-cache", action="store_true",
                        help="停用 LLM 摘要快取（每篇重新呼叫）")
    args = parser.parse_args(argv)
    if args.live and args.seed == str(ROOT / "data" / "seed.json"):
        args.seed = str(ROOT / "data" / "curated.json")  # 範例店家不進真實網站

    # 摘要器先建立：缺 key/模型在收集前明確報錯，不靜默降級、不浪費抓取
    summary_mode = args.summarize
    if args.llm_fixture and summary_mode == "extractive":
        summary_mode = "llm"
    try:
        fixture = (summarize.load_llm_fixture(args.llm_fixture)
                   if args.llm_fixture else None)
        summarizer = summarize.create_summarizer(
            summary_mode, cache_dir=args.cache_dir,
            use_cache=not args.no_cache, fixture=fixture)
    except (summarize.SummaryConfigError, OSError, ValueError) as err:
        parser.error(str(err))
        return 2
    if summary_mode == "llm" and not args.llm_fixture:
        print("LLM 摘要（BYOK）：已對應文章的標題+節錄將送到你設定的服務，"
              "費用計入你的帳戶；快取命中不重打 API。")
    elif summary_mode == "ollama" and not args.llm_fixture:
        print("Ollama 摘要：已對應文章的標題+節錄只送到本機 Ollama 服務。")

    # Place ID 對應來源：fixture 離線示範，或 BYOK 即時查詢（缺 key 明確報錯）
    place_id_search = None
    if args.place_id_fixture:
        place_id_search = placeid.fixture_search_fn(placeid.load_fixture(args.place_id_fixture))
    elif args.map_place_ids:
        try:
            api_key = placeid.get_api_key()
        except placeid.PlaceIdError as err:
            parser.error(str(err))
            return 2
        print("Place ID 對應：每家尚無 place_id 的餐廳一次 Text Search"
              "（Places API New，費用計入你的 Google 帳戶；"
              "Text Search 免費額度與單價見 README）。")
        place_id_search = placeid.live_search_fn(api_key)

    osm_pois = []
    live_meta = None
    if args.live:
        if __package__ in (None, ""):
            from pipeline import live
            from pipeline.collectors import rss
        else:
            from . import live
            from .collectors import rss

        osm_pois, osm_date = live.collect_osm_all(args.cache_dir)
        posts, ptt_date = live.collect_ptt_all(args.cache_dir)
        articles, blog_status = live.collect_blogs(args.cache_dir, shared=args.local_blogs)
        feed = {"blog_articles": articles, "ptt_posts": posts}
        for url in args.rss_url or []:
            feed["blog_articles"].extend(rss.recent_items(rss.fetch_feed(url)))
        live_meta = {"osm_updated_at": osm_date, "ptt_updated_at": ptt_date,
                     "ptt_posts": len(posts), "blogs": blog_status,
                     "min_articles": scoring.MIN_ARTICLES}
        print(f"OSM {len(osm_pois)} 家（{osm_date}）、PTT 近一年食記 {len(posts)} 篇（{ptt_date}）、"
              f"部落格文章 {sum(b['posts'] for b in blog_status)} 篇")
    elif args.sample:
        if __package__ in (None, ""):
            from pipeline.collectors import osm as osm_collector
        else:
            from .collectors import osm as osm_collector

        feed = load_json(args.feed)
        fixture = Path(args.osm_fixture)
        if fixture.exists():
            osm_pois = osm_collector.parse_overpass_response(load_json(fixture))
    elif args.fetch_osm or args.fetch_ptt or args.rss_url:
        feed, osm_pois = collect_live(args)
    elif place_id_search is not None:
        feed = {"blog_articles": [], "ptt_posts": []}  # 只做 Place ID 對應
    else:
        parser.error("請加 --live 真實建置或 --sample 離線建置，或指定 --fetch-osm/--fetch-ptt/--rss-url")
        return 2

    try:
        result = build(args.seed, feed, args.out, args.queue,
                       osm_pois=osm_pois, max_distance_m=args.max_distance_m,
                       place_id_search=place_id_search, summarizer=summarizer, live_meta=live_meta)
    except placeid.PlaceIdError as err:
        print(f"Place ID 對應失敗：{err}", file=sys.stderr)
        return 1
    print(
        f"建置完成：{result['restaurants']} 家餐廳"
        f"（OSM 合併 {result['osm_merged']} 筆、新增 {result['osm_added']} 家），"
        f"部落格對應 {result['matched_blog']} 篇（抽取店名 {result['extracted_blog']} 篇），"
        f"PTT 對應 {result['matched_ptt']} 篇（抽取店名 {result['extracted_ptt']} 篇），"
        f"審核佇列 {result['queued']} 筆，涵蓋城市以外略過 {result['out_of_scope']} 篇"
    )
    if place_id_search is not None:
        print(f"Place ID 對應：查詢 {result['place_id_searches']} 家、"
              f"自動對應 {result['place_id_mapped']} 家、"
              f"已有跳過 {result['place_id_skipped']} 家、"
              f"進審核佇列 {result['place_id_queued']} 家")
    if result["summary_mode"] != "extractive":
        print(f"摘要（{result['summary_mode']}）：API 呼叫 {result['summary_calls']} 次、"
              f"快取命中 {result['summary_cache_hits']} 篇、"
              f"失敗降級抽取式 {result['summary_fallbacks']} 篇")
    print(f"輸出：{args.out}\n佇列：{args.queue}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
