import json
import unittest
from datetime import date

from pipeline import placeid

TODAY = date(2026, 12, 14)


def restaurant(**overrides):
    base = {
        "id": "r1", "name": "範例拉麵", "branch": None, "district": "中山區",
        "address": "台北市中山區範例街2號", "lat": 25.0521, "lng": 121.5208,
        "place_id": None,
    }
    base.update(overrides)
    return base


def candidate(pid="ChIJ_x", name="範例拉麵", address="台北市中山區範例街2號",
              lat=25.0522, lng=121.5209, types=("restaurant", "food")):
    return {
        "id": pid,
        "displayName": {"text": name},
        "formattedAddress": address,
        "location": {"latitude": lat, "longitude": lng},
        "types": list(types),
    }


class TestScoreCandidate(unittest.TestCase):
    def test_exact_match_scores_high(self):
        self.assertGreaterEqual(placeid.score_candidate(restaurant(), candidate()), 0.95)

    def test_far_and_different_name_scores_low(self):
        far = candidate(name="完全不同的店", address="高雄市前鎮區中山路1號",
                        lat=22.61, lng=120.31)
        self.assertLess(placeid.score_candidate(restaurant(), far), 0.5)

    def test_non_food_type_penalized(self):
        food = placeid.score_candidate(restaurant(), candidate())
        shop = placeid.score_candidate(restaurant(), candidate(types=("store",)))
        self.assertLess(shop, food)

    def test_missing_fields_renormalize(self):
        bare = {"id": "ChIJ_bare", "displayName": {"text": "範例拉麵"}}
        self.assertEqual(placeid.score_candidate(restaurant(), bare), 1.0)

    def test_build_query_includes_branch_and_district(self):
        q = placeid.build_query(restaurant(branch="中山店"))
        self.assertIn("範例拉麵", q)
        self.assertIn("中山店", q)
        self.assertIn("中山區", q)


class TestMapPlaceIds(unittest.TestCase):
    def test_auto_accept_writes_only_place_id_fields(self):
        r = restaurant()
        report, queue = placeid.map_place_ids(
            [r], lambda _: [candidate()], today=TODAY)
        self.assertEqual(report, {"mapped": 1, "skipped": 0, "queued": 0, "searches": 1})
        self.assertEqual(queue, [])
        self.assertEqual(r["place_id"], "ChIJ_x")
        self.assertEqual(r["place_id_source"], "places_text_search")
        self.assertGreaterEqual(r["place_id_confidence"], 0.9)
        self.assertEqual(r["place_id_mapped_at"], "2026-12-14")

    def test_ambiguous_branches_go_to_queue(self):
        # 兩家同名分店候選分數接近 -> 不自動對應
        cands = [candidate(pid="ChIJ_a"), candidate(pid="ChIJ_b", lat=25.0520)]
        r = restaurant()
        report, queue = placeid.map_place_ids([r], lambda _: cands, today=TODAY)
        self.assertEqual(report["mapped"], 0)
        self.assertIsNone(r["place_id"])
        self.assertEqual(queue[0]["reason"], "place_id_ambiguous")
        self.assertEqual({c["place_id"] for c in queue[0]["candidates"]},
                         {"ChIJ_a", "ChIJ_b"})

    def test_not_found_goes_to_queue(self):
        report, queue = placeid.map_place_ids(
            [restaurant()], lambda _: [], today=TODAY)
        self.assertEqual(report["queued"], 1)
        self.assertEqual(queue[0]["reason"], "place_id_not_found")
        self.assertEqual(queue[0]["candidates"], [])

    def test_low_confidence_goes_to_queue(self):
        weak = candidate(name="別家店", address="台北市大安區和平東路1號",
                         lat=25.026, lng=121.543)
        report, queue = placeid.map_place_ids(
            [restaurant()], lambda _: [weak], today=TODAY)
        self.assertEqual(report["mapped"], 0)
        self.assertEqual(queue[0]["reason"], "place_id_ambiguous")

    def test_existing_place_id_skipped_not_overwritten(self):
        manual = restaurant(place_id="ChIJ_manual")
        calls = []
        report, queue = placeid.map_place_ids(
            [manual], lambda r: calls.append(r) or [candidate()], today=TODAY)
        self.assertEqual(report["skipped"], 1)
        self.assertEqual(report["searches"], 0)
        self.assertEqual(calls, [])  # 不發查詢、不花錢
        self.assertEqual(manual["place_id"], "ChIJ_manual")
        self.assertNotIn("place_id_source", manual)

    def test_queue_and_output_contain_no_google_fields(self):
        # 條款原則：Google 名稱/地址只在記憶體評分，不落盤
        secret_name = "Google專屬名稱XYZ"
        secret_addr = "Google專屬地址XYZ路99號"
        cands = [
            candidate(pid="ChIJ_a", name=secret_name, address=secret_addr),
            candidate(pid="ChIJ_b", name=secret_name, address=secret_addr, lat=25.0520),
        ]
        r = restaurant()
        _, queue = placeid.map_place_ids([r], lambda _: cands, today=TODAY)
        dumped = json.dumps({"restaurant": r, "queue": queue}, ensure_ascii=False)
        self.assertNotIn(secret_name, dumped)
        self.assertNotIn(secret_addr, dumped)
        self.assertNotIn("displayName", dumped)
        self.assertNotIn("formattedAddress", dumped)


class TestFixtureAndKey(unittest.TestCase):
    def test_fixture_search_by_id_and_missing(self):
        search = placeid.fixture_search_fn({"r1": [candidate()]})
        self.assertEqual(len(search(restaurant())), 1)
        self.assertEqual(search(restaurant(id="unknown")), [])

    def test_missing_key_raises_explicit_error(self):
        with self.assertRaises(placeid.PlaceIdError):
            placeid.get_api_key(env={})
        self.assertEqual(placeid.get_api_key(env={"GOOGLE_PLACES_API_KEY": " k "}), "k")


if __name__ == "__main__":
    unittest.main()
