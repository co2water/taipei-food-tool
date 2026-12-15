"""Google Place ID 對應：為尚無 place_id 的餐廳找對應的 Google 地點。

條款原則（Google Maps Platform 條款）：
- 只永久儲存 place_id（條款明文允許無限期保存）。
- 候選比對用到的 Google 回傳欄位（名稱/地址/座標/類型）只在記憶體中評分，
  不落盤：輸出餐廳檔與審核佇列都不含 Google 名稱/地址，佇列只存
  候選 place_id + 信心 + 我方餐廳資訊，供人工在 Google 地圖上核對後填回 seed。
- API key 為 BYOK：只從環境變數 GOOGLE_PLACES_API_KEY 讀取，
  絕不寫入檔案、log 或錯誤訊息。

流程：店名 + 行政區/地址組 Text Search（Places API New）-> 候選評分
（店名相似度/座標距離/地址相似度/類型）-> 信心 >= 0.9 且與第二名
差距 >= 0.05 才自動寫入；其餘進審核佇列（place_id_ambiguous /
place_id_not_found）。已有 place_id（含人工填在 seed 者）一律跳過不覆寫。
"""
from __future__ import annotations

import difflib
import json
import os
import time
import urllib.error
import urllib.request
from datetime import date

if __package__ in (None, ""):
    from pipeline import matching
else:
    from . import matching

TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
# 只請求比對必需欄位；回傳內容不保存（見模組 docstring）
FIELD_MASK = "places.id,places.displayName,places.formattedAddress,places.location,places.types"
ENV_KEY = "GOOGLE_PLACES_API_KEY"

AUTO_ACCEPT_THRESHOLD = 0.9
AUTO_ACCEPT_MARGIN = 0.05
FOOD_TYPES = {
    "restaurant", "food", "cafe", "bakery", "bar", "meal_takeaway",
    "meal_delivery", "coffee_shop", "fast_food_restaurant",
}


class PlaceIdError(RuntimeError):
    pass


def get_api_key(env=None):
    """從環境變數讀 BYOK key；缺 key 明確報錯，不靜默跳過。"""
    key = (env if env is not None else os.environ).get(ENV_KEY, "").strip()
    if not key:
        raise PlaceIdError(
            f"未設定 {ENV_KEY} 環境變數。Place ID 對應為 BYOK："
            f"請先 export {ENV_KEY}=<你的 Places API (New) key>，"
            "或改用 --place-id-fixture 離線示範。"
        )
    return key


def build_query(restaurant):
    """Text Search 查詢字串：店名 + 分店 + 行政區（無行政區用地址）+ 台北。"""
    parts = [restaurant.get("name", ""), restaurant.get("branch") or ""]
    parts.append(restaurant.get("district") or restaurant.get("address") or "")
    parts.append("台北市")
    return " ".join(p for p in parts if p).strip()


def _distance_score(distance_m):
    if distance_m is None:
        return None
    if distance_m <= 100:
        return 1.0
    if distance_m <= 300:
        return 0.85
    if distance_m <= 1000:
        return 0.5
    if distance_m <= 3000:
        return 0.2
    return 0.0


def _address_score(ours, theirs):
    if not ours or not theirs:
        return None
    a, b = matching.normalize_name(ours), matching.normalize_name(theirs)
    if not a or not b:
        return None
    return difflib.SequenceMatcher(None, a, b).ratio()


def score_candidate(restaurant, candidate):
    """候選評分 0~1。candidate 為 Places API New 單一 place 物件（僅記憶體使用）。

    權重：店名 0.55 / 座標距離 0.20 / 地址 0.15 / 類型 0.10，
    缺漏的面向不計入並重新正規化權重。
    """
    display_name = (candidate.get("displayName") or {}).get("text", "")
    name_score = matching.name_similarity(restaurant.get("name", ""), display_name)
    # 分店名出現在 Google 名稱中加分、明確不同分店扣分（沿用 matching 的包含判定）
    branch = restaurant.get("branch")
    branch_bonus = 0.0
    if branch and display_name:
        nb = matching.normalize_name(branch)
        nd = matching.normalize_name(display_name)
        if nb and nb in nd:
            branch_bonus = 0.03
    parts = [(name_score, 0.55)]
    location = candidate.get("location") or {}
    dist = _distance_score(matching.haversine_m(
        restaurant.get("lat"), restaurant.get("lng"),
        location.get("latitude"), location.get("longitude"),
    ))
    if dist is not None:
        parts.append((dist, 0.20))
    addr = _address_score(restaurant.get("address"), candidate.get("formattedAddress"))
    if addr is not None:
        parts.append((addr, 0.15))
    types = candidate.get("types")
    if types:
        parts.append((1.0 if FOOD_TYPES.intersection(types) else 0.0, 0.10))
    total_weight = sum(w for _, w in parts)
    score = sum(s * w for s, w in parts) / total_weight + branch_bonus
    return max(0.0, min(1.0, score))


def rank_candidates(restaurant, candidates):
    """回傳 [(place_id, score)] 由高到低；無 id 的候選丟棄。只保留 id 與分數。"""
    scored = [
        (c["id"], round(score_candidate(restaurant, c), 4))
        for c in candidates or [] if c.get("id")
    ]
    return sorted(scored, key=lambda pair: pair[1], reverse=True)


def map_place_ids(restaurants, search_fn, today=None,
                  threshold=AUTO_ACCEPT_THRESHOLD, margin=AUTO_ACCEPT_MARGIN):
    """對尚無 place_id 的餐廳執行對應（原地修改 restaurants）。

    search_fn(restaurant) -> Places API New 候選清單（list[dict]，僅記憶體）。
    回傳 (report, queue)：report 含 mapped/skipped/queued/searches 計數；
    queue 條目只含我方餐廳資訊 + 候選 place_id/信心，不含任何 Google 欄位。
    """
    mapped_at = (today or date.today()).isoformat()
    report = {"mapped": 0, "skipped": 0, "queued": 0, "searches": 0}
    queue = []
    for restaurant in restaurants:
        if restaurant.get("place_id"):
            report["skipped"] += 1  # 已有（含人工填寫）不覆寫
            continue
        report["searches"] += 1
        ranked = rank_candidates(restaurant, search_fn(restaurant))
        best_id, best_score = ranked[0] if ranked else (None, 0.0)
        second_score = ranked[1][1] if len(ranked) > 1 else 0.0
        if best_id and best_score >= threshold and best_score - second_score >= margin:
            restaurant["place_id"] = best_id
            restaurant["place_id_source"] = "places_text_search"
            restaurant["place_id_confidence"] = best_score
            restaurant["place_id_mapped_at"] = mapped_at
            report["mapped"] += 1
        else:
            report["queued"] += 1
            queue.append({
                "item": {
                    "restaurant_id": restaurant.get("id"),
                    "restaurant_name": restaurant.get("name"),
                    "branch": restaurant.get("branch"),
                    "district": restaurant.get("district"),
                    "address": restaurant.get("address"),
                },
                "candidates": [
                    {"place_id": pid, "confidence": score} for pid, score in ranked[:5]
                ],
                "confidence": best_score,
                "threshold": threshold,
                "reason": "place_id_not_found" if not ranked else "place_id_ambiguous",
            })
    return report, queue


def fixture_search_fn(fixture):
    """離線示範用 search_fn：fixture 為 {restaurant_id 或查詢字串: [候選...]}。

    候選格式同 Places API New（id/displayName/formattedAddress/location/types），
    內容應為虛構範例；查無對應 key 回空清單（示範 place_id_not_found）。
    """
    def search(restaurant):
        if restaurant.get("id") in fixture:
            return fixture[restaurant["id"]]
        return fixture.get(build_query(restaurant), [])
    return search


def load_fixture(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return data.get("candidates", data) if isinstance(data, dict) else {}


def text_search(query, api_key, timeout=30, max_retries=2, _sleep=time.sleep):
    """Places API (New) Text Search 一次查詢；429/5xx 有限重試。

    key 只放在 header，不進 URL/log/例外訊息。回傳候選清單（僅供記憶體評分）。
    """
    body = json.dumps({
        "textQuery": query,
        "languageCode": "zh-TW",
        "regionCode": "TW",
        "maxResultCount": 5,
    }).encode("utf-8")
    last_error = None
    for attempt in range(max_retries + 1):
        request = urllib.request.Request(
            TEXT_SEARCH_URL, data=body, method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": api_key,
                "X-Goog-FieldMask": FIELD_MASK,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return payload.get("places", [])
        except urllib.error.HTTPError as err:
            last_error = err
            if err.code not in (429, 500, 502, 503, 504) or attempt == max_retries:
                raise PlaceIdError(
                    f"Places Text Search 失敗（HTTP {err.code}），"
                    "請確認 key、Places API (New) 啟用狀態與額度。"
                ) from None
            _sleep(2 ** attempt)
        except (urllib.error.URLError, TimeoutError) as err:
            last_error = err
            if attempt == max_retries:
                raise PlaceIdError(f"Places Text Search 連線失敗：{err}") from None
            _sleep(2 ** attempt)
    raise PlaceIdError(f"Places Text Search 失敗：{last_error}")


def live_search_fn(api_key, delay=0.2, _sleep=time.sleep):
    """正式 search_fn：每家一次 Text Search，請求間隔 delay 秒限速。"""
    state = {"first": True}

    def search(restaurant):
        if not state["first"] and delay:
            _sleep(delay)
        state["first"] = False
        return text_search(build_query(restaurant), api_key)
    return search
