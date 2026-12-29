"""真實建置路徑：快取與失敗沿用、行政區、精簡輸出、大量資料下的配對規則。全部離線。"""
import http.client
import json
import tempfile
import unittest
import unittest.mock
import urllib.error
import zlib
from datetime import date
from pathlib import Path

from pipeline import build as build_module
from pipeline import extract, geo, live, local_blogs, matching, merge, scoring, tidy
from pipeline.collectors import blogs, osm, ptt

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 15)


def post(n, day, title="[食記] 台北大安 測試小店", push=3):
    return {"title": title, "url": f"https://www.ptt.cc/bbs/Food/{n}", "date": day,
            "author": f"user{n}", "push_count": push, "is_review": True, "source": "ptt"}


def place(name, ref, lat=25.0263, lng=121.5436, **extra):
    element = {"type": "node", "id": ref, "lat": lat, "lon": lng,
               "tags": {"name": name, "amenity": "restaurant", **extra}}
    return osm.parse_overpass_response({"elements": [element]})[0]


class TestDistricts(unittest.TestCase):
    def test_known_points(self):
        locator = geo.DistrictLocator.load()
        self.assertEqual(locator.locate(25.0339, 121.5645), "信義區")   # 台北 101
        self.assertEqual(locator.locate(25.0478, 121.5170), "中正區")   # 台北車站
        self.assertEqual(locator.locate(25.1023, 121.5485), "士林區")   # 故宮
        self.assertEqual(locator.locate(25.0143, 121.4638), "板橋區")   # 板橋車站
        self.assertEqual(locator.locate(25.1677, 121.4456), "淡水區")   # 淡水老街
        self.assertEqual(locator.locate(24.9677, 121.5420), "新店區")   # 新店捷運站
        self.assertEqual(locator.locate(25.0093, 121.5181), "永和區")   # 頂溪站
        self.assertEqual(locator.locate(25.1283, 121.7431), "仁愛區")   # 基隆廟口
        self.assertEqual(locator.locate(24.9537, 121.2256), "中壢區")   # 中壢車站
        self.assertEqual(locator.locate(24.8016, 120.9716), "新竹東區")  # 新竹車站
        self.assertEqual(locator.locate(24.8390, 121.0040), "竹北市")   # 竹北車站
        self.assertEqual(locator.locate(24.1510, 120.6636), "台中西區")  # 勤美
        self.assertEqual(locator.locate(24.3480, 120.5870), "台中大安區")
        self.assertEqual(locator.locate(24.7547, 121.7582), "宜蘭市")   # 宜蘭車站
        self.assertEqual(locator.locate(23.9930, 121.6014), "花蓮市")   # 花蓮車站
        self.assertEqual(locator.locate(24.5300, 121.5000), "大同鄉")
        self.assertEqual(locator.locate(24.5703, 120.8223), "苗栗市")   # 苗栗車站
        self.assertEqual(locator.locate(23.9660, 120.9690), "埔里鎮")
        self.assertEqual(locator.locate(24.0530, 121.1620), "仁愛鄉")   # 清境
        self.assertEqual(locator.locate(22.0030, 120.7450), "恆春鎮")
        self.assertEqual(locator.locate(22.3540, 120.3790), "琉球鄉")
        self.assertEqual(locator.locate(24.0817, 120.5385), "彰化市")   # 彰化車站
        self.assertEqual(locator.locate(23.7118, 120.5410), "斗六市")   # 斗六車站
        self.assertEqual(locator.locate(22.7937, 121.1230), "台東市")   # 台東車站
        self.assertEqual(locator.locate(22.0480, 121.5480), "蘭嶼鄉")
        self.assertEqual(locator.locate(23.5650, 119.5660), "馬公市")
        self.assertEqual(locator.locate(24.4330, 118.3170), "金城鎮")
        self.assertEqual(locator.locate(26.1500, 119.9270), "南竿鄉")
        self.assertIsNone(locator.locate(24.4800, 118.0900))            # 廈門
        self.assertEqual(locator.locate(22.9971, 120.2025), "中西區")   # 赤崁樓
        self.assertEqual(locator.locate(22.9971, 120.2126), "台南東區")  # 台南車站東側
        self.assertEqual(locator.locate(22.6874, 120.3075), "左營區")   # 左營高鐵站
        self.assertEqual(locator.locate(22.6266, 120.2816), "鹽埕區")   # 駁二一帶
        self.assertEqual(locator.locate(23.4791, 120.4411), "嘉義西區")  # 嘉義車站
        self.assertEqual(locator.locate(22.6690, 120.4860), "屏東市")   # 屏東車站
        self.assertIsNone(locator.locate(None, None))
        # 東港漁港緊貼界線：地址寫明東港鎮就用地址；離得遠的地址不採信
        shops = [{"source": "osm", "lat": 22.46835, "lng": 120.44314, "name": "甲", "address": "屏東縣東港鎮朝隆路39號"},
                 {"source": "osm", "lat": 22.6690, "lng": 120.4860, "name": "乙", "address": "屏東縣東港鎮朝隆路39號"}]
        tidy.prepare(shops, locator)
        self.assertEqual([s["district"] for s in shops], ["東港鎮", "屏東市"])


class TestPttHistory(unittest.TestCase):
    def test_date_from_url_has_year(self):
        self.assertEqual(
            ptt.date_from_url("https://www.ptt.cc/bbs/Food/M.1765756800.A.1B2.html"), "2025-12-15")
        self.assertIsNone(ptt.date_from_url("https://example.com/x"))

    def test_search_page_url(self):
        self.assertNotIn("page=", ptt.board_search_url("台北"))
        self.assertTrue(ptt.board_search_url("台北", page=3).endswith("&page=3"))

    def test_backfill_stops_at_one_year_then_increments(self):
        pages = {1: [post(1, "2026-12-14")], 2: [post(2, "2026-06-01")],
                 3: [post(3, "2025-11-01")], 4: [post(4, "2025-10-01")]}
        calls = []

        def fetch(_query, page):
            calls.append(page)
            return [dict(p) for p in pages[page]]

        with tempfile.TemporaryDirectory() as tmp:
            posts, _ = live.collect_ptt(tmp, today=TODAY, fetch=fetch)
            self.assertEqual(calls, [1, 2, 3])
            self.assertEqual(len(posts), 2)  # 超過一年的不留
            calls.clear()
            live.collect_ptt(tmp, today=TODAY, fetch=fetch)
            self.assertEqual(calls, [1])     # 第一頁都看過就停

    def test_interrupted_backfill_resumes(self):
        state = {"broken": True}

        def fetch(_query, page):
            if page == 2 and state["broken"]:
                raise urllib.error.URLError("timeout")
            return [post(page, "2026-12-14" if page == 1 else "2025-01-01")]

        with tempfile.TemporaryDirectory() as tmp:
            posts, updated = live.collect_ptt(tmp, today=TODAY, fetch=fetch)
            self.assertEqual((len(posts), updated), (1, None))
            state["broken"] = False
            _, updated = live.collect_ptt(tmp, today=TODAY, fetch=fetch)
            self.assertEqual(updated, "2026-12-15")


class TestOsmCache(unittest.TestCase):
    def test_reuse_then_fall_back_to_stale(self):
        calls = []

        minimum = live.OSM_MIN_POIS["臺北市"]

        def good(city):
            calls.append(city)
            return [{"name": "x"}] * minimum

        def bad(_city):
            raise urllib.error.URLError("502")

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(OSError):
                live.collect_osm(tmp, today=TODAY, fetch=bad)
            live.collect_osm(tmp, today=TODAY, fetch=good)
            live.collect_osm(tmp, today=date(2026, 12, 20), fetch=good)
            self.assertEqual(calls, ["臺北市"])  # 7 天內不重抓
            pois, day = live.collect_osm(tmp, today=date(2027, 1, 5), fetch=bad)
            self.assertEqual((len(pois), day), (minimum, "2026-12-15"))
            _, day = live.collect_osm(tmp, today=date(2027, 1, 5), fetch=lambda _c: [{"name": "x"}])
            self.assertEqual(day, "2026-12-15")  # 筆數異常少也不採用

    def test_half_of_a_merged_area_missing_is_rejected(self):
        def fetch(name):  # 新竹市正常、新竹縣回空的：不能只存一半
            return [{"name": name}] * (1000 if name == "新竹市" else 0)

        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            live.collect_osm(tmp, today=TODAY, fetch=fetch, city="hsinchu")

    def test_city_never_fetched_is_skipped(self):
        def fetch(city):
            if city != "臺北市":
                raise urllib.error.URLError("502")
            return [{"name": city}] * live.OSM_MIN_POIS["臺北市"]

        with tempfile.TemporaryDirectory() as tmp:
            pois, _ = live.collect_osm_all(tmp, today=TODAY, fetch=fetch)
            self.assertEqual({p["name"] for p in pois}, {"臺北市"})

        def down(_city):
            raise urllib.error.URLError("502")

        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(OSError):
            live.collect_osm_all(tmp, today=TODAY, fetch=down)  # 全部沒有資料才算失敗

    def test_both_cities_cached_apart(self):
        def fetch(city):
            return [{"name": city}] * live.OSM_MIN_POIS["臺北市"]

        with tempfile.TemporaryDirectory() as tmp:
            pois, day = live.collect_osm_all(tmp, today=TODAY, fetch=fetch)
            self.assertEqual({p["name"] for p in pois}, {"臺北市", "新北市", "桃園市", "新竹市", "新竹縣", "臺中市", "臺南市", "高雄市", "宜蘭縣", "花蓮縣",
                                                         "基隆市", "苗栗縣", "南投縣", "屏東縣",
                                                         "彰化縣", "雲林縣", "嘉義市", "嘉義縣", "臺東縣",
                                                         "澎湖縣", "金門縣", "連江縣"})
            self.assertEqual(day, TODAY.isoformat())

    def test_cut_off_response_keeps_old_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = [{"name": "甲"}] * live.OSM_MIN_POIS["臺南市"]
            live.collect_osm(tmp, today=TODAY, fetch=lambda name: good, city="tainan")

            for error in (http.client.IncompleteRead(b"["), EOFError(), zlib.error()):
                def cut(name):
                    raise error
                pois, day = live.collect_osm(tmp, today=date(2026, 12, 30), fetch=cut, city="tainan")
                self.assertEqual((len(pois), day), (len(good), TODAY.isoformat()))


class TestPttQueries(unittest.TestCase):
    def test_queries_merged_without_duplicates(self):
        def fetch(query, page):
            if page > 1:
                raise urllib.error.HTTPError("u", 404, "end", {}, None)
            same = {"url": "https://www.ptt.cc/bbs/Food/M.1.html", "title": "[食記] 新北板橋 甲",
                    "date": TODAY.isoformat(), "is_review": True}
            own = {**same, "url": f"https://www.ptt.cc/bbs/Food/{query}.html"}
            return [same, own]

        with tempfile.TemporaryDirectory() as tmp:
            posts, day = live.collect_ptt_all(tmp, today=TODAY, fetch=fetch, queries=("台北", "新北"))
            self.assertEqual(len(posts), 3)
            self.assertEqual(day, TODAY.isoformat())


class TestMatchingAtScale(unittest.TestCase):
    def match(self, item, restaurants):
        return matching.match_items([item], restaurants, build_module.PTT_THRESHOLD)

    def test_branch_tail_only_strips_places(self):
        self.assertEqual(matching.split_branch("鼎泰豐天母店"), ("鼎泰豐", "天母店"))
        self.assertEqual(matching.split_branch("漢來海港天母店"), ("漢來海港", "天母店"))
        self.assertEqual(matching.split_branch("西門麵店"), ("西門麵店", None))
        self.assertEqual(matching.split_branch("公館現做早餐店"), ("公館現做早餐店", None))

    def test_place_or_dish_only_names_never_match(self):
        for name, shop in (("西門", "西門麵店"), ("公館", "公館食堂"),
                           ("煲仔飯", "煲仔飯"), ("北海道旭川", "北海道旭川拉麵")):
            matched, queue = self.match({"restaurant_name": name}, [place(shop, 1)])
            self.assertEqual((len(matched), len(queue)), (0, 1), name)

    def test_extra_type_words_still_match(self):
        self.assertEqual(
            len(self.match({"restaurant_name": "磐石坊"}, [place("磐石坊印度料理", 1)])[0]), 1)

    def test_same_name_branches_are_not_guessed(self):
        shops = [place("某某牛排", 1, lat=25.03), place("某某牛排", 2, lat=25.09)]
        matched, queue = self.match({"restaurant_name": "某某牛排"}, shops)
        self.assertEqual(matched, [])
        self.assertEqual(queue[0]["reason"], "ambiguous_branch")
        shops[0]["district"], shops[1]["district"] = "大安區", "士林區"
        matched, _ = self.match({"restaurant_name": "某某牛排", "district": "士林區"}, shops)
        self.assertEqual(matched[0][1]["osm_id"], 2)

    def test_description_is_not_a_branch(self):
        candidate = extract.extract_candidates("[食記] 台北 祥星記 好吃燒臘便當店", source="ptt")[0]
        self.assertEqual((candidate["name"], candidate["branch"]), ("祥星記", None))

    def test_neighbouring_osm_shops_with_similar_names_stay_separate(self):
        shops, report = merge.merge_restaurants([], [place("永和豆漿", 1), place("豆漿", 2),
                                                     place("永和豆漿", 3)])
        self.assertEqual(len(shops), 2)
        self.assertEqual(len(report["merged"]), 1)
        self.assertEqual(report["possible_duplicates"], [])


class TestScoreThreshold(unittest.TestCase):
    def test_needs_three_distinct_authors(self):
        posts = [post(n, "2026-12-01") for n in range(3)]
        self.assertTrue(scoring.score_restaurant({"ptt_posts": posts}, TODAY)["ranked"])
        self.assertFalse(scoring.score_restaurant({"ptt_posts": posts[:2]}, TODAY)["ranked"])
        for p in posts:
            p["author"] = "same"
        self.assertFalse(scoring.score_restaurant({"ptt_posts": posts}, TODAY)["ranked"])


class TestTidyAndOutput(unittest.TestCase):
    def test_unsafe_website_dropped(self):
        self.assertIsNone(tidy.safe_url("javascript:alert(1)"))
        self.assertEqual(tidy.safe_url(" https://example.com "), "https://example.com")

    def test_cuisine_cleanup_and_guess(self):
        self.assertEqual(tidy.clean_cuisine(["水餃、麵點、滷味", "regional"]), ["餃子", "小吃"])
        self.assertEqual(tidy.guess_cuisine("老王牛肉麵", "restaurant"), (["牛肉麵"], "name"))
        self.assertEqual(tidy.guess_cuisine("某某軒", "restaurant"), ([], None))

    def test_live_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "restaurants.json"
            feed = {"blog_articles": [], "ptt_posts": [
                post(1, "2026-12-01"), post(2, "2026-12-02", "[食記] 台北 沒收錄的店")]}
            build_module.build(
                ROOT / "data" / "curated.json", feed, out, Path(tmp) / "queue.json",
                today=TODAY, osm_pois=[place("測試小店", 7, website="javascript:alert(1)")],
                live_meta={"osm_updated_at": "2026-12-15"})
            data = json.loads(out.read_text(encoding="utf-8"))
        shop = data["restaurants"][0]
        self.assertEqual((shop["id"], shop["district"]), ("node-7", "大安區"))
        self.assertNotIn("website", shop)
        self.assertNotIn("provenance", shop)
        self.assertNotIn("summary", shop)      # 只有標題時不拿標題充當摘要
        self.assertFalse(shop["score"]["ranked"])
        self.assertEqual(len(data["latest_posts"]), 2)
        self.assertNotIn("restaurant_id", data["latest_posts"][0])
        self.assertEqual(data["latest_posts"][1]["restaurant_id"], "node-7")


    def test_recommended_shop_missing_from_osm_is_added(self):
        listed = {"districts": {"大安區": [{"name": "甲家小館", "kind": "麵食"}]}}
        item = dict(post(1, "2026-12-01", "[食記] 台北大安 甲家小館"), address="台北市大安區甲路8號", phone="27001234", district="大安區")
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(build_module.recommend, "load", return_value=listed), \
                unittest.mock.patch.object(build_module.doors, "load", return_value={"points": {"大安區": {"甲路||||8": [25.03, 121.54]}}}):
            out = Path(tmp) / "restaurants.json"
            build_module.build(ROOT / "data" / "curated.json", {"blog_articles": [], "ptt_posts": [item]}, out, Path(tmp) / "queue.json",
                               today=TODAY, osm_pois=[place("測試小店", 7)], live_meta={"osm_updated_at": "2026-12-15"})
            data = json.loads(out.read_text(encoding="utf-8"))
        shop = data["restaurants"][-1]
        self.assertEqual((shop["name"], shop["at"], shop["phone"], data["meta"]["count"]), ("甲家小館", "door", "02 2700 1234", len(data["restaurants"])))
        self.assertIn(shop["id"], [x.get("id") for x in data["recommendations"]["台北市"]["大安區"]])
        self.assertEqual(data["latest_posts"][0]["restaurant_id"], shop["id"])


class TestLocalBlogs(unittest.TestCase):
    CONFIG = {"blogs": [{"name": "遠", "host": "far.example", "collect": "local"}, {"name": "近", "host": "near.example"}]}

    def collect(self, tmp, **options):
        config = Path(tmp) / "config.json"
        config.write_text(json.dumps(self.CONFIG), encoding="utf-8")
        asked = []

        def fetch(blog, _since):
            asked.append(blog["host"])
            return [{"title": "t", "url": f"https://{blog['host']}/1", "date": "2026-12-20", "scope": "tainan"}]
        posts, status = live.collect_blogs(tmp, date(2026, 12, 24), config, fetch, **options)
        return asked, [p["url"] for p in posts], status

    def test_uses_the_handed_over_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            shared = Path(tmp) / "shared.json"
            shared.write_text(json.dumps({"far.example": {"fetched_at": "2026-12-22", "facts": 5, "posts": [
                {"title": "a", "url": "https://far.example/new", "date": "2026-12-21", "scope": "tainan"},
                {"title": "b", "url": "https://far.example/old", "date": "2025-01-01", "scope": "tainan"}]}}), encoding="utf-8")
            asked, urls, status = self.collect(tmp, shared=shared)
            self.assertEqual(asked, ["near.example"])
            self.assertEqual(urls, ["https://far.example/new", "https://near.example/1"])
            self.assertEqual(status[0]["updated_at"], "2026-12-22")

    def test_both_keeps_trying_and_falls_back_to_the_newer_copy(self):
        """時好時壞的站：照常去連；連不上時，用快取和自己電腦收集的結果裡較新的一份。"""
        def run(handed, cached, works=False):
            with tempfile.TemporaryDirectory() as tmp:
                def copy(name, day):
                    path = Path(tmp) / f"{name}.json"
                    if day:
                        path.write_text(json.dumps({"flaky.example": {"fetched_at": day, "facts": blogs.FACTS_VERSION, "posts": [
                            {"title": name, "url": f"https://flaky.example/{name}", "date": "2026-12-01", "scope": "tainan"}]}}), encoding="utf-8")
                    return path
                shared = copy("handed", handed)
                copy("blogs", cached)
                config = Path(tmp) / "config.json"
                config.write_text(json.dumps({"blogs": [{"name": "時好時壞", "host": "flaky.example", "collect": "both"}]}), encoding="utf-8")
                asked = []

                def fetch(_blog, since):
                    asked.append(since)
                    if not works:
                        raise ValueError("REST API 回應不是 JSON")
                    return [{"title": "n", "url": "https://flaky.example/fresh", "date": "2026-12-23", "scope": "tainan"}]
                posts, status = live.collect_blogs(tmp, date(2026, 12, 24), config, fetch, shared=shared)
                return asked, [p["url"].rsplit("/", 1)[1] for p in posts], status[0]["updated_at"]
        self.assertEqual(run("2026-12-22", "2026-12-20"), (["2026-12-19"], ["handed"], "2026-12-22"))
        self.assertEqual(run("2026-12-20", "2026-12-22"), (["2026-12-19"], ["blogs"], "2026-12-22"))
        self.assertEqual(run("2026-12-22", "2026-12-22")[1], ["blogs"])  # 同一天時用快取
        self.assertEqual(run("2026-12-22", None), (["2026-12-19"], ["handed"], "2026-12-22"))
        self.assertEqual(run(None, "2026-12-22"), (["2026-12-19"], ["blogs"], "2026-12-22"))
        self.assertEqual(run("2026-12-22", "2026-12-20", works=True), (["2026-12-19"], ["fresh", "handed"], "2026-12-24"))

    def test_robots_refusal_outranks_older_copies(self):
        """任一邊看到 robots.txt 不允許後，就算另一邊連不上，也不能再用更早收集的文章。"""
        with tempfile.TemporaryDirectory() as tmp:
            config, shared, cache = (Path(tmp) / name for name in ("config.json", "shared.json", "blogs.json"))
            config.write_text(json.dumps({"blogs": [{"name": "時好時壞", "host": "flaky.example", "collect": "both"}]}), encoding="utf-8")

            def copy(day):
                return json.dumps({"flaky.example": {"fetched_at": day, "facts": blogs.FACTS_VERSION, "posts": [
                    {"title": "t", "url": "https://flaky.example/1", "date": "2026-12-01", "scope": "tainan"}]}})

            def build(day, result):
                fetch = unittest.mock.Mock(side_effect=[result])
                return len(live.collect_blogs(tmp, date(2026, 12, day), config, fetch, shared=shared)[0])
            refused, blocked = blogs.RobotsDisallowed("flaky.example"), ValueError("REST API 回應不是 JSON")
            # 每日更新看到不允許
            shared.write_text(copy("2026-12-20"), encoding="utf-8")
            cache.write_text(copy("2026-12-22"), encoding="utf-8")
            self.assertEqual([build(23, refused), build(24, blocked), build(25, blocked)], [0, 0, 0])
            shared.write_text(copy("2026-12-26"), encoding="utf-8")  # 之後又允許，自己的電腦收集到了
            self.assertEqual(build(27, blocked), 1)
            # 自己的電腦看到不允許
            shared.write_text(json.dumps({"flaky.example": {"fetched_at": None, "refused_at": "2026-12-28", "posts": []}}), encoding="utf-8")
            self.assertEqual([build(28, blocked), build(29, blocked)], [0, 0])
            self.assertEqual(build(30, []), 0)
            self.assertNotIn("refused_at", json.loads(cache.read_text(encoding="utf-8"))["flaky.example"])

    def test_local_run_collects_both_kinds(self):
        with unittest.mock.patch.object(local_blogs, "collect_blogs", return_value=([], [])) as collect:
            local_blogs.main("unused")
        pick = collect.call_args.kwargs["pick"]
        self.assertEqual([bool(pick(b)) for b in ({"collect": "local"}, {"collect": "both"}, {})], [True, True, False])

    def test_missing_file_falls_back_to_fetching(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.collect(tmp, shared=Path(tmp) / "none.json")[0], ["far.example", "near.example"])

    def test_republished_posts_leave_the_cache(self):
        """整年重抓時，連快取裡的舊文一起拿掉；平常只補抓新文章時不動快取。"""
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"blogs": [{"name": "近", "host": "near.example", "type": "wordpress"}]}), encoding="utf-8")
            def run(facts):
                Path(tmp, "blogs.json").write_text(json.dumps({"near.example": {"fetched_at": "2026-12-22", "facts": facts, "posts": [
                    {"title": "a", "url": "https://near.example/old", "date": "2026-09-05", "scope": "tainan"}]}}), encoding="utf-8")
                return [p["url"] for p in live.collect_blogs(tmp, date(2026, 12, 24), config, lambda *_, **limit: asked.append(limit) or [])[0]]
            asked = []
            self.assertEqual(run(1), [])
            self.assertEqual(run(blogs.FACTS_VERSION), ["https://near.example/old"])
            self.assertEqual(asked, [{"at_least": -5}, {}])

    def test_refetch_date_reloads_the_year_once(self):
        """分類有增減的站：快取不比 refetch 新就整年重抓，抓過之後照常只補最近幾天。"""
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"blogs": [{"name": "近", "host": "near.example", "type": "wordpress", "refetch": "2026-12-22"}]}), encoding="utf-8")
            Path(tmp, "blogs.json").write_text(json.dumps({"near.example": {"fetched_at": "2026-12-22", "facts": blogs.FACTS_VERSION, "posts": []}}), encoding="utf-8")
            asked = []
            for _ in range(2):
                live.collect_blogs(tmp, date(2026, 12, 24), config, lambda _blog, since, **limit: asked.append((since, bool(limit))) or [])
            self.assertEqual([full for _since, full in asked], [True, False])
            self.assertLess(asked[0][0], "2026-01-01")
            self.assertGreater(asked[1][0], "2026-12-01")

    def test_feed_with_old_id_also_drops_republished_posts(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            for extra, left in (({}, 1), ({"old_id": 100}, 0)):
                config.write_text(json.dumps({"blogs": [{"name": "近", "host": "near.example", "type": "rss", "feed": "x", **extra}]}), encoding="utf-8")
                Path(tmp, "blogs.json").write_text(json.dumps({"near.example": {"fetched_at": "2026-12-22", "facts": 1, "posts": [
                    {"title": "a", "url": "https://near.example/old", "date": "2026-09-05", "scope": "tainan"}]}}), encoding="utf-8")
                self.assertEqual(len(live.collect_blogs(tmp, date(2026, 12, 24), config, lambda *_, **_limit: [])[0]), left)

    def test_short_full_refetch_keeps_the_cache(self):
        """整年重抓卻少了兩成以上：沿用快取，也不記成新版，明天再試。"""
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"blogs": [{"name": "近", "host": "near.example", "type": "wordpress"}]}), encoding="utf-8")
            old = {"near.example": {"fetched_at": "2026-12-22", "facts": 1, "posts": [
                {"title": "a", "url": f"https://near.example/{n}", "date": "2026-09-05", "scope": "tainan"} for n in range(10)]}}
            Path(tmp, "blogs.json").write_text(json.dumps(old), encoding="utf-8")

            def fetch(_blog, _since, at_least=0):
                self.assertEqual(at_least, 3)
                raise ValueError("只拿到 0 篇")
            self.assertEqual(len(live.collect_blogs(tmp, date(2026, 12, 24), config, fetch)[0]), 10)
            kept = json.loads(Path(tmp, "blogs.json").read_text(encoding="utf-8"))["near.example"]
            self.assertEqual((kept["facts"], kept["fetched_at"]), (1, "2026-12-22"))

    def test_pick(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.collect(tmp, pick=lambda b: b.get("collect") == "local")[0], ["far.example"])


if __name__ == "__main__":
    unittest.main()
