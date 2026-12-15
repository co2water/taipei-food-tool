# 台北餐廳地圖

**網站：<https://co2water.github.io/taipei-food-tool/>**

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-lightgrey)

台北市 12 區約 1.4 萬家餐廳、咖啡店與小吃的地圖和列表，附上 PTT 美食版近一年的食記連結。
每天由 GitHub Actions 更新並部署到 GitHub Pages，沒有伺服器、沒有會員系統，月成本 US$0。
程式碼開源，任何人都可以 fork 一份自己的。

> repo 只放程式碼、行政區界線（OSM，ODbL）與虛構範例，不放抓取結果、Google 資料或文章全文。
> 資料政策見 [docs/DATA_POLICY.md](docs/DATA_POLICY.md)。

## 快速開始

需求：Python 3.10+（零第三方依賴）。Windows 把 `python3` 換成 `py`。

```bash
# 1. 跑測試（離線）
python3 -m unittest discover -s tests

# 2. 抓真實資料並建置（第一次約 2–5 分鐘，之後用快取，約 10 秒）
python3 -m pipeline.build --live
#    或用虛構範例離線建置：python3 -m pipeline.build --sample

# 3. 本機預覽
python3 -m http.server 8000 --directory site
# 開 http://localhost:8000
```

## 架構

```
pipeline/            Python 資料管線（標準函式庫，零依賴）
  collectors/
    osm.py           OpenStreetMap Overpass 餐廳 POI（查詢/解析分離）
    ptt.py           PTT 美食版列表與文章解析（禮貌限速、只收食記類）
    rss.py           部落格 RSS / Atom 解析
  live.py            真實建置的收集流程：快取、增量、失敗沿用上一版
  geo.py             由座標判定行政區
  tidy.py            菜系整理、穩定 id、輸出精簡檔
  extract.py         店名抽取（PTT/RSS 標題與內文規則、停用詞防護、信心分數）
  merge.py           OSM POI 合併去重（距離/地址判定、provenance、穩定 id）
  matching.py        店名正規化、相似度、信心分數、審核佇列
  placeid.py         Google Place ID 對應（只存 place_id，候選欄位不落盤）
  scoring.py         貝葉斯收縮、新鮮度衰減、業配降權、權重合成
  summarize.py       抽取式摘要（預設）+ LLM BYOK / 本機 Ollama 選配、快取、失敗降級
  build.py           CLI：seed + 收集結果 -> site/data/restaurants.json
site/                靜態前端（vanilla HTML/CSS/JS，無建置步驟）
data/                curated.json 為自己策展的店；seed.json 與 sample-* 為虛構範例；
                     taipei-districts.json 為行政區界線；review-queue.json（不進 repo）為人工審核佇列
tests/               unittest（fixture 離線測試）
.github/workflows/   CI 測試 + 每日建置並部署 GitHub Pages
```

## 資料來源與合規

| 來源 | 方式 | 保存內容 |
|---|---|---|
| OpenStreetMap | Overpass API | POI 基本資料（ODbL，標註來源） |
| PTT 美食版 | 禮貌抓取（限速、UA、每日增量） | 標題/日期/作者 ID/推噓數/連結 + 自寫摘要，不轉載全文 |
| 美食部落格 | RSS/Atom | 標題/日期/來源/連結 + 自寫摘要，不轉載全文 |
| Dcard 美食板 | **不自動蒐集**（協議禁止） | 僅外連搜尋入口 + 人工投稿連結 |
| Google Places | BYOK 選配 | 不保存；使用者自己的 key 即時抓取 |

評分權重：部落格食記 55% / PTT 推噓情緒 20% / 社群策展 25%，缺的項目按比例重算。
近一年要有 3 位以上不同作者寫過才計分、才進排行榜；未達門檻的店只列食記連結。
PTT 對應門檻 0.93（店名常為簡稱，門檻更嚴），低信心進 `data/review-queue.json` 人工審核。
Google 評分不入排行，只在詳情頁即時顯示。

## Google Places BYOK 設定

1. 在 Google Cloud 建立專案並啟用 Places API (New)，建立 API key 並設定 HTTP referrer 限制。
2. 打開網站，在右側「Google Places（BYOK 選配）」貼上 key（只存你瀏覽器的 localStorage）。
3. 餐廳需有 `place_id` 才會即時抓評分與最多 5 則評論；沒填 key 或沒 Place ID 時只顯示地圖外連。

## Place ID 對應（pipeline）

為尚無 `place_id` 的餐廳批次對應 Google 地點，之後詳情頁 BYOK 才能即時抓取：

```bash
# 離線示範（虛構 fixture，不發網路請求）
python3 -m pipeline.build --sample --place-id-fixture data/sample-place-ids.json

# 正式對應（BYOK：key 只從環境變數讀，不寫入任何檔案）
export GOOGLE_PLACES_API_KEY=<你的 Places API (New) key>
python3 -m pipeline.build --fetch-osm --map-place-ids
```

- 條款原則：**只永久儲存 `place_id`**（Google 條款明文允許）；候選比對用的
  名稱/地址/座標/類型只在記憶體評分，不寫入輸出與審核佇列——佇列只存
  候選 `place_id` + 信心 + 我方餐廳資訊，人工核對後把正確 id 填回 seed 即可。
- 評分：店名相似度 55% / 座標距離 20% / 地址相似度 15% / 餐飲類型 10%；
  信心 ≥0.9 且領先第二名 ≥0.05 才自動寫入（附來源/信心/日期），
  歧義或找不到進 `data/review-queue.json`（`place_id_ambiguous` / `place_id_not_found`）。
  已有 `place_id`（含人工填寫）跳過不覆寫、也不發查詢。
- 費用：每家尚無 `place_id` 的餐廳一次 Text Search（Places API New）。
  依 2026-12 查證的定價，Text Search 約 US$32–40/千次、每月有免費額度
  （以 Google 官方定價頁為準）；1,000 家全量對應約 US$32–40 一次性，
  之後增量只查新店。缺 key 時 `--map-place-ids` 會明確報錯，不會靜默跳過。

## LLM 摘要（BYOK 選配）

預設 `--summarize extractive` 零成本、不發任何請求。想要 AI 結構化摘要
（自寫 80–150 字摘要、優缺點、招牌品項、價格提及、情緒 -1..1、疑似業配標記）
可三選一：

```bash
# 離線示範（虛構 fixture，不發網路請求；第二次跑會命中快取）
python3 -m pipeline.build --sample --llm-fixture data/sample-llm-summaries.json \
  --out /tmp/llm-demo.json --queue /tmp/llm-demo-queue.json

# OpenAI-compatible BYOK（OpenAI / Gemini 相容端點 / 其他相容服務）
export LLM_API_KEY=<你的 key>          # 只放環境變數，勿寫入檔案
export LLM_MODEL=<模型名>
export LLM_BASE_URL=https://api.openai.com/v1   # 可選，預設 OpenAI
python3 -m pipeline.build --fetch-osm --fetch-ptt --rss-url <RSS> --summarize llm

# 本機 Ollama（免費；節錄只送到本機服務）
export OLLAMA_MODEL=<本機模型名>       # OLLAMA_HOST 可選，預設 http://localhost:11434
python3 -m pipeline.build --fetch-osm --fetch-ptt --rss-url <RSS> --summarize ollama
```

- 只摘要**已對應到餐廳**的文章，未歸戶/非台北範圍不呼叫，避免浪費費用。
  輸入只送標題 + 節錄（標題截 300 字、節錄截 4,000 字），不送、不存全文；
  prompt 要求自寫、不抄襲原文句子、不杜撰未提及的菜色價格。
- 情緒（-1..1）轉換為 0..1 供既有評分使用；疑似業配會標記並在評分降權。
  詳情頁標示「AI 摘要 / 抽取式摘要」與疑似業配。
- 快取：`data/.cache/`（已列入 .gitignore），以文章 URL + 內容 hash + 模型名為 key，
  命中不重打 API；`--cache-dir` 可改位置，`--no-cache` 可停用。
  快取只存摘要結果與 URL/模型，不存節錄、不存 key。
- 失敗處理：逾時/429/5xx 有限重試後逐篇降級為抽取式
  （`summary_source=extractive_fallback`），不中斷整批建置；建置結果印出
  API 呼叫數 / 快取命中 / 失敗降級數。缺 key 或模型時明確報錯，不靜默降級。
- 費用估算：每篇約 1–2k input tokens + 數百 output tokens；
  以各家定價為準（例如小型模型每千篇通常在數美元以內），
  快取後每日增量只付新文章的費用。Ollama 本機路徑完全免費，
  代價是自備硬體與較慢速度。
- 隱私：選 `llm` 時，文章標題與節錄會送到**你自己選的**服務商，
  受該服務商條款約束；介意者請用 Ollama 本機路徑或維持抽取式。
  Key 只從環境變數讀取，不進檔案、快取、log 或錯誤訊息。

## 網站

- 搜尋店名、菜系、路名，用空格隔開多個條件；可依行政區、菜系、有沒有食記、收藏篩選。
- 「列表 / 地圖 / 並排」切換。地圖用 Leaflet + OpenStreetMap 圖磚，店多時自動聚合；
  離線或 CDN 載入失敗時列表照常可用。圖磚使用須遵守 OSM tile usage policy。
- 每家店有固定網址（例如 `#node-123456`），可以直接分享。
- 收藏只存在瀏覽器 localStorage。

## 真實資料怎麼來（`--live`）

- **店家**：Overpass 查詢台北市行政區域內的餐廳、咖啡店、速食、酒吧。滿 7 天才重抓；
  Overpass 常滿載，會以指數退避重試，仍失敗就沿用上一版。
- **食記**：PTT Food 版搜尋「台北」。第一次回溯近一年（約 12 頁、每頁間隔 2 秒），
  之後每天只抓到整頁都看過為止。日期由文章網址的時間戳取得。
- **快取**放在 `data/.cache/`，不進 repo；GitHub Actions 用 actions/cache 保存。
- **自己策展的店**寫在 `data/curated.json`，欄位會優先於 OSM；`community_score`（0–1）計入評分。
- **部落格**：加 `--rss-url <RSS>`（可重複）。目前網站還沒接任何部落格，加之前請先看該站條款。

`--fetch-osm`、`--fetch-ptt` 是不帶快取的單次抓取，保留給除錯用。

## 店名抽取與合併規則

- 抽取規則（依信心）：內文「店名：X」標籤 > 標題引號店名 > 地址鄰近 > PTT/RSS 標題結構
  （`[食記] 地區/店名`、`【台北美食】店名｜…`、`店名-地區`）> 菜系尾綴。
  地區名、單獨菜系詞（火鍋/拉麵…）、行銷詞（必吃/推薦…）不算店名。
  PTT 實測格式另有地點前綴與空格分詞：「台北大安 店名 總店 描述…」、
  「台北大安—店名｜…」、「台北 中山 店名 …」皆可抽出店名／分店／行政區；
  商場與車站段（新光三越、捷運站）不當店名。
- 每個候選帶 `rule` 與信心分數；文章已帶 `restaurant_name` 時走既有路徑不覆蓋。
- OSM 合併：不同名但同位置（≤30m）只記錄疑似重複供人工確認，不自動合併；
  新餐廳 id 為 slug + 短 hash（重跑穩定）；行政區由地址判定，抽不到留 null 不猜。
- `--sample` 離線示範含 OSM fixture（`data/sample-osm.json`）：重複合併 1 筆、
  同名遠距分店保留、新增 1 家，餐廳由 6 家變 8 家。

- 同名分店分數並列、又分不出是哪一家時不歸戶（`ambiguous_branch`），不會隨便掛到其中一家。
- 抽出來的名字只剩地名或料理名（「西門」「日本料理」）時不歸戶。

## 已知限制

- PTT 食記約兩成能自動對到店家：很多店 OSM 還沒收錄，或標題沒寫清楚店名。
  對不到的仍列在「PTT 最新台北食記」。
- PTT 列表頁只有標題和推文數，所以沒有內文摘要；推文數是推減噓，不是分開的推與噓。
- 目前多數店家還沒滿 3 位作者，排行榜可能是空的。
- OSM 由志工維護，會有歇業未更新、缺地址或缺菜系的店。沒有菜系標籤時用店名判斷，詳情頁會註明。
- Google 評分需要自備金鑰，而且店家要先有 `place_id`（見上方 Place ID 對應）。
- GitHub 會在 repo 連續 60 天沒有活動後停用排程，到 Actions 頁重新啟用即可。

## 部署自己的一份

1. Fork 這個 repo，把 `site/app.js` 的 `REPO`、`site/index.html` 頁尾連結，以及
   `pipeline/collectors/` 裡的 `USER_AGENT` 換成你的。
2. Settings → Pages → Source 選 **GitHub Actions**，再到 Actions 頁啟用 workflow。
3. 手動執行一次 `Build data & deploy site`，之後每天自動更新。

## 貢獻

餐廳校正、食記投稿、程式改進都歡迎，見 [CONTRIBUTING.md](CONTRIBUTING.md)。
授權：MIT（見 [LICENSE](LICENSE)）。
版本紀錄見 [CHANGELOG.md](CHANGELOG.md)。
