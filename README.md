# 台灣餐廳地圖

**網站：<https://co2water.github.io/taipei-food-tool/>**

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-lightgrey)

台灣 22 個縣市（含澎湖、金門、馬祖）約 5 萬家餐廳、咖啡店與小吃的地圖和列表，附上 PTT 美食版和 61 個美食部落格近一年的食記連結。
也可以用 [MCP](#mcp) 讓你自己的 AI agent 直接查。
每天由 GitHub Actions 更新並部署到 GitHub Pages，沒有伺服器、沒有會員系統，月成本 US$0。
程式碼開源，任何人都可以 fork 一份自己的。

> repo 只放程式碼、行政區界線（OSM，ODbL）、人工整理的名單（米其林、推薦的店名對照）、食記寫到的門牌座標與虛構範例，
> 不放文章標題與內文、Google 資料。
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

## MCP

`taipei-food-mcp` 讓支援 MCP 的 agent（Claude Code、Claude Desktop、Cursor 等）查這份資料。
唯讀、不需要金鑰；資料取自網站，每天更新，本機快取 6 小時。需要先安裝 [uv](https://docs.astral.sh/uv/)。

Claude Code：

```bash
claude mcp add taipei-food -s user -- uvx --from git+https://github.com/co2water/taipei-food-tool taipei-food-mcp
```

Claude Desktop、Cursor 等用設定檔的 agent：

```json
{
  "mcpServers": {
    "taipei-food": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/co2water/taipei-food-tool", "taipei-food-mcp"]
    }
  }
}
```

只接受網址的 agent：先執行下面這行，再連 `http://127.0.0.1:8765/mcp`。只聽本機，沒有登入機制，不要轉發到公開網路。

```bash
uvx --from git+https://github.com/co2water/taipei-food-tool taipei-food-mcp --http --port 8765
```

| 工具 | 用途 |
|---|---|
| `search_restaurants` | 依店名、路名、行政區、菜系、每人費用、米其林獎項或座標附近找店 |
| `get_restaurant` | 一家店的地址、電話、營業時間、地圖與食記連結 |
| `search_food_posts` | 找近一年食記，含地圖還沒收錄的店；可分來源、每人費用、排除疑似業配 |
| `recommend_restaurants` | 台北市、新北市、基隆市、桃園市、新竹縣市、苗栗縣、台中市、彰化縣、南投縣、雲林縣、嘉義縣市、台南市、高雄市、屏東縣、宜蘭縣、花蓮縣、台東縣、澎湖縣、金門縣、連江縣（馬祖）各行政區推薦，每區最多 10 家，附依據與食記連結 |
| `list_options` | 行政區、菜系、來源清單與資料日期 |

可以這樣問：「永康街附近 500 公尺有什麼牛肉麵？」「最近一個月信義區有哪些新食記，不要業配。」
「大安區推薦 10 家餐廳」「信義區每人 500 以下的火鍋有哪些？」「大安區有哪些米其林一星？」

MCP 只回傳標題、事實與連結，不含食記內文。`TAIPEI_FOOD_DATA` 可指向自己的 `restaurants.json`（網址或路徑）。

## 架構

```
pipeline/            Python 資料管線（標準函式庫，零依賴）
  collectors/
    osm.py           OpenStreetMap Overpass 餐廳 POI（查詢/解析分離）
    ptt.py           PTT 美食版列表與文章解析（禮貌限速、只收食記類）
    blogs.py         部落格食記（WordPress REST API 或 RSS；來源清單在 data/blogs.json）
    rss.py           通用 RSS / Atom 解析
  live.py            真實建置的收集流程：快取、增量、失敗沿用上一版
  geo.py             由座標判定行政區
  addresses.py       地址與電話的抽取、門牌比對
  prices.py          每人費用的判讀與推估
  cities.py          涵蓋的城市與行政區；要加城市從這裡開始
  recommend.py       20 個地區的各區推薦（每區最多 10 家）
  michelin.py        把米其林名單標到店家上，補上 OSM 沒收錄的店
  places.py          把 OSM 沒收錄、但會推薦的店補上地圖
  doors.py           門牌座標的查詢與整理
  locate.py          用現有店名比對標題，以電話、門牌、行政區佐證
  tidy.py            菜系整理、穩定 id、輸出精簡檔
  extract.py         店名抽取（PTT/RSS 標題與內文規則、停用詞防護、信心分數）
  merge.py           OSM POI 合併去重（距離/地址判定、provenance、穩定 id）
  matching.py        店名正規化、相似度、信心分數、審核佇列
  placeid.py         Google Place ID 對應（只存 place_id，候選欄位不落盤）
  scoring.py         貝葉斯收縮、新鮮度衰減、業配降權、權重合成
  summarize.py       抽取式摘要（預設）+ LLM BYOK / 本機 Ollama 選配、快取、失敗降級
  build.py           CLI：seed + 收集結果 -> site/data/restaurants.json
taipei_food_mcp/     MCP 伺服器（獨立套件，唯一需要安裝依賴的部分）
site/                靜態前端（vanilla HTML/CSS/JS，無建置步驟）
data/                curated.json 為自己策展的店；michelin.json 為米其林名單；recommend.json 為各區推薦的店名對照；doors.json 為食記地址的門牌座標；seed.json 與 sample-* 為虛構範例；
                     *-districts.json 為各城市行政區界線；review-queue.json（不進 repo）為人工審核佇列
tests/               unittest（fixture 離線測試）
.github/workflows/   CI 測試 + 每日建置並部署 GitHub Pages
```

## 資料來源與合規

| 來源 | 方式 | 保存內容 |
|---|---|---|
| OpenStreetMap | Overpass API | POI 基本資料與門牌點（ODbL，標註來源） |
| 縣市政府門牌座標資料 | 政府資料開放平臺：[臺北市](https://data.gov.tw/dataset/155472)、[新北市](https://data.gov.tw/dataset/168887)、[桃園市](https://data.gov.tw/dataset/157689)、[臺南市](https://data.gov.tw/dataset/120044)、[彰化縣](https://data.gov.tw/dataset/170727)、[花蓮縣](https://data.gov.tw/dataset/175221) | 門牌座標（政府資料開放授權條款第 1 版） |
| 交通部觀光署旅館民宿資料 | [政府資料開放平臺](https://data.gov.tw/dataset/7780) | 宜蘭縣門牌位置的推估（政府資料開放授權條款第 1 版） |
| 內政部警政署傷亡道路交通事故資料 | 政府資料開放平臺 [114 年](https://data.gov.tw/dataset/177136)、[當年](https://data.gov.tw/dataset/13139)，107–113 年各年度 | 宜蘭縣門牌位置的推估：只用地點寫了門牌的紀錄，不存事故內容（政府資料開放授權條款第 1 版） |
| PTT 美食版 | 禮貌抓取（限速、UA、每日增量） | 標題/日期/作者 ID/推噓數/連結 + 自寫摘要，不轉載全文 |
| 美食部落格 | 公開 REST API 或 RSS（先查 robots.txt） | 標題/日期/來源/連結/店址/是否疑似業配，不存內文 |
| 米其林指南 | **不抓官網**（官網禁止自動抓取）；依公開報導人工整理 | 店名/獎項/地址，不含評語、照片與標誌 |
| Dcard 美食板 | **不自動蒐集**（協議禁止） | 僅外連搜尋入口 + 人工投稿連結 |
| Google Places | BYOK 選配 | 不保存；使用者自己的 key 即時抓取 |

評分權重：部落格食記 55% / PTT 推噓情緒 20% / 社群策展 25%，缺的項目按比例重算。
部落格目前只計作者人數，不評情緒：標題與內文幾乎都是好評，用詞彙計分沒有鑑別力。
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

- 搜尋店名、菜系、路名，用空格隔開多個條件；可依行政區、菜系、每人費用、米其林獎項、有沒有食記、收藏篩選。
- 「附近」用瀏覽器定位，依直線距離由近到遠排列。位置只留在瀏覽器裡計算，不儲存、不傳給本站；
  開啟地圖時會向 OpenStreetMap 下載附近的圖磚。定位需要 HTTPS 或 localhost。
- 篩選條件會寫進網址（例如 `?district=大安區&michelin=star&view=map`），「分享這個結果」可直接複製或叫出手機的分享選單。
  收藏與定位不會寫進網址。
- 「列表 / 地圖 / 並排」切換。地圖用 Leaflet + OpenStreetMap 圖磚，店多時自動聚合；
  離線或 CDN 載入失敗時列表照常可用。圖磚使用須遵守 OSM tile usage policy。
- 每家店有固定網址（例如 `#node-123456`），可以直接分享。
- 收藏只存在瀏覽器 localStorage。

## 每人費用

分三級：500 元以下、501–3,000 元、超過 3,000 元。依序採用下列來源，詳情頁會寫明是哪一種：

1. 站長在 `data/curated.json` 填的 `price_per_person`，或米其林名單 `info` 裡查證過的 `price`。
2. 食記寫明的單人花費（人均、每人、吃到飽、無菜單套餐），顯示金額；多篇取中位數。
3. 食記列出的餐點價格，只推估級距。合菜、熱炒等多人分食的店，以及落在 500 元附近的，不推估。
4. 早餐、手搖飲、便當等店型與平價連鎖品牌，推估 500 元以下。

都沒有就是「價位未取得」，篩選時不列出，並顯示少列了幾家。規則在 `pipeline/prices.py`，
資料檔存有實際金額，要改級距只需改 `LOW_MAX`、`MID_MAX` 和前端的 `PRICE_TIERS`。
只抽取金額，不保存內文。Google 的價位資料依條款不能保存，所以沒有使用。

## 各區推薦

推薦頁有地圖，選了行政區時標出推薦的順序。OSM 沒收錄的店用食記寫的地址查門牌座標，補成地圖上的店（`pipeline/places.py`，id 是 `place-` 開頭）；查不到地址或門牌的只列在清單。2026-12-29 時約 1,390 家裡有約 1,170 家在地圖上。

- 門牌座標在 `data/doors.json`，只存食記與店名對照寫到的地址。每天的建置只讀這個檔，不連外查詢；新食記的地址要等重新整理才會有座標：把門牌資料放進一個資料夾，執行 `python -m pipeline.doors 資料夾`（檔名規則見該檔開頭）。
- 「18 之 1 號」和「18 號」分開查，鄉下可能差好幾百公尺。查不到時，用同號的其他「之幾」，或同一側相差 10 號以內最近的門牌推估，而且同一側相差 20 號以內的其他門牌都要在 150 公尺內。拿五個縣市的真實門牌檢驗，誤差中位數約 5 公尺，超過 150 公尺的不到 2%；頁面與 MCP 都會註明是推估。
- 宜蘭縣沒有公開的門牌座標，改用警政署的交通事故資料：地點常寫「某路 42 號前」並附座標。同一側相差 20 號以內至少要有兩個不同的點、而且七成以上在 150 公尺內才採用；同一側推不出來時也看對面，但前後的號碼都要有。最近的紀錄差到 11–20 號時誤差較大（中位數約 44 公尺）。拿六個有門牌資料的縣市、約 1,400 個食記寫到的地址檢驗，誤差中位數 14 公尺，超過 150 公尺的約 0.6%；那六個縣市以市區為主，鄉下門牌較疏，誤差會大一些。檔案命名為 `yilan-112.crash.zip` 這樣，直接放下載的原檔即可。
- 食記裡的電話只在區碼相符、別處的店沒在用時才採用。
- 50 公尺內店名幾乎一樣、電話與門牌也不衝突的，視為地圖上原有的那家，不重複新增。
- 食記滿一年退出資料後，補上的店也會跟著退出地圖。

目前有台北市 12 區、新北市 29 區、桃園市 13 區、新竹縣市 16 個鄉鎮市區、台中市 29 區、台南市 37 區、高雄市 38 區、宜蘭縣 12 個鄉鎮市、花蓮縣 13 個、屏東縣 33 個、基隆市 7 區、苗栗縣 18 個鄉鎮市、彰化縣 26 個、南投縣 13 個、雲林縣 20 個、嘉義縣市 20 個、台東縣 16 個、澎湖縣 6 個、金門縣 6 個與連江縣 4 個，每區最多 10 家，每次建置由 `pipeline/recommend.py` 重新計算：

- 依據只有兩項：米其林獎項，以及近一年有幾位不同作者寫過（部落格與 PTT）。這不是評分，本站也沒有試吃。
- 疑似業配、懶人包、一篇寫好幾家店、遊記、婚宴場地和負評標題的食記不計（標題有「攻略」「清單」、其實開頭就寫明只講一家店的，人工對照裡有這家店時照算）；地圖標示為連鎖品牌的店（同名的店過半標了品牌時，漏標的也算）、咖啡店、甜點店、冰飲與點心專賣店、標示歇業或暫停營業的店不列。有分店的餐廳仍可能列入。
- 星級餐廳每區最多 3 家；只有米其林、近一年沒人寫過的店最多 4 家，第 3 家起排在有兩位作者寫過的店之後。同分時非星級的先，再看最近的食記日期。
- 名次由程式計算。`data/recommend.json` 是人工整理的店名對照，用來認出食記在寫哪一家、補招牌、地址與提醒。地圖沒收錄的店，要列在這個檔，或同一門牌有兩位作者寫到同一個店名，才會成為候選。食記滿一年退出資料後，店家也會自動退出推薦。
- 依據不多：二十個地區合計約 65% 的店近一年只有一位作者寫過；有依據、也能確認店家的店不足 10 家時就少列。
- 2026-12-29 的家數如下，每天的建置會變動；網頁和 MCP 都會寫明哪幾區沒有推薦。台北、台中、台南、高雄、新北與新竹有米其林指南，其他地區只看食記；只有一位作者的比例越高，參考價值越低。

| 地區 | 推薦 | 有推薦的行政區 | 列滿 10 家的行政區 | 只有一位作者寫過 |
|---|---|---|---|---|
| 台北市 | 115 家 | 12 / 12 | 10 | 45% |
| 新北市 | 140 家 | 24 / 29 | 7 | 66% |
| 基隆市 | 35 家 | 6 / 7 | 2 | 86% |
| 桃園市 | 104 家 | 13 / 13 | 7 | 64% |
| 新竹縣市 | 54 家 | 14 / 16 | 3 | 48% |
| 苗栗縣 | 71 家 | 14 / 18 | 4 | 70% |
| 台中市 | 141 家 | 26 / 29 | 9 | 57% |
| 彰化縣 | 76 家 | 18 / 26 | 4 | 75% |
| 南投縣 | 59 家 | 10 / 13 | 4 | 86% |
| 雲林縣 | 40 家 | 9 / 20 | 0 | 85% |
| 嘉義縣市 | 41 家 | 9 / 20 | 2 | 66% |
| 台南市 | 122 家 | 26 / 37 | 6 | 62% |
| 高雄市 | 155 家 | 24 / 38 | 10 | 46% |
| 屏東縣 | 65 家 | 20 / 33 | 2 | 94% |
| 宜蘭縣 | 72 家 | 11 / 12 | 5 | 75% |
| 花蓮縣 | 46 家 | 9 / 13 | 3 | 61% |
| 台東縣 | 36 家 | 9 / 16 | 1 | 81% |
| 澎湖縣 | 7 家 | 3 / 6 | 0 | 100% |
| 金門縣 | 1 家 | 1 / 6 | 0 | 100% |
| 連江縣 | 10 家 | 3 / 4 | 0 | 100% |

## 米其林標註

依《臺灣米其林指南 2026》標註 433 家（基隆、桃園、苗栗、彰化、南投、雲林、嘉義、屏東、宜蘭、花蓮、台東、澎湖、金門、馬祖不在指南範圍）：
- 台北 155 家：三星 2、二星 9、一星 36、必比登推介 37、入選 71。官方公布的台北總數是 156 家，公開名單中只找得到 155 個店名。
- 新北 44 家：必比登推介 18、入選 26，沒有星級餐廳。
- 新竹市 27 家：必比登推介 7、入選 20；新竹縣 27 家：一星 1、必比登推介 10、入選 16。
- 台中 63 家：三星 1、一星 5、必比登推介 23、入選 34。
- 台南 61 家：一星 1、必比登推介 30、入選 30；高雄 56 家：一星 6、必比登推介 21、入選 29。

「入選」就是以前的「米其林餐盤」，指南已改名。

- 名單在 `data/michelin.json`，每年夏天公布後人工更新；指南每月也會公布少量新入選，不會自動加入。
- OSM 已收錄的店用 `osm` 欄位指定，其餘由名單新增。台北市的座標取自臺北市門牌位置數值資料（政府資料開放授權）；
  其他城市取自 OSM 的店家點與門牌點，萬里三姐妹農家樂、淡水春餘園子的鄉間門牌 OSM 沒有，暫時只列在清單、不上地圖。
- 同名店家搬遷後留在 OSM 的舊點，用 `replaces` 移除。
- `info` 是人工查證的電話、官網、營業時間、每人費用與訂位連結，逐項附來源（`sources`）與查證日期（`checked`），
  查不到就不填；暫停營業或即將歇業的店用 `status` 標出。資料會過時，更新時請一併改 `checked`。

## 真實資料怎麼來（`--live`）

- **店家**：Overpass 依行政區域分別查詢各縣市的餐廳、咖啡店、速食、酒吧。每市滿 7 天才重抓；
  Overpass 常滿載，會和公開鏡像輪流重試、間隔逐次加長，仍失敗就沿用上一版。
- **食記**：PTT Food 版搜尋「台北」「新北」「桃園」「新竹」「台中」「台南」「高雄」「宜蘭」「花蓮」「基隆」「苗栗」「南投」「屏東」「彰化」「雲林」「嘉義」「台東」「澎湖」「金門」「馬祖」，以及中壢、竹北、羅東、礁溪、頭份、墾丁、員林、斗六和 12 個新北大區
  （有些標題只寫區名）。第一次回溯近一年（每頁間隔 2 秒），之後每天只抓到整頁都看過為止。日期由文章網址的時間戳取得。
- **判斷是哪個市**：先看文章裡的門牌（「新北市板橋區…號」），再看標題開頭的地名（「新北板橋」「竹北」「台中大安區」）。
  不同城市的同名區在資料裡加上市名：「大安區」是台北的，台中的寫成「台中大安區」，台南的東區寫成「台南東區」，基隆的信義區寫成「基隆信義區」；「東區」「北區」之類沒寫市名就不判定。
  新竹市與新竹縣合成「新竹縣市」，嘉義市與嘉義縣合成「嘉義縣市」，因為標題多半只寫「新竹」「嘉義」。
  「新店」「金山」「楊梅」「永康」「岡山」「三星」「瑞穗」「公館」「潮州」「成功」「布袋」這類名稱單獨出現時常是別的意思（新開的店、水果、路名…），要寫成「新北新店」或「新店區」才算；
  「新北投」是台北市北投區。「台南擔仔麵」「台南虱目魚」「宜蘭三星蔥」「花蓮扁食」「屏東肉圓」「萬巒豬腳」「嘉義雞肉飯」「池上便當」「金門麵線」「馬祖老酒」當成料理名，標題另有地點時以那個地點為準。「基隆路」在台北，不是基隆。「墾丁」「小琉球」「日月潭」「清境」「奮起湖」「都蘭」「吉貝」「二崁」「小金門」「東莒」「西莒」歸到所在的鄉鎮。
- **快取**放在 `data/.cache/`，不進 repo；GitHub Actions 用 actions/cache 保存。
- **自己策展的店**寫在 `data/curated.json`，欄位會優先於 OSM；`community_score`（0–1）計入評分。
- **部落格**：來源在 `data/blogs.json`，目前 61 個。替既有來源加分類時，要同時寫 `"refetch": "日期"`，下次建置才會把整年重抓一次。第一次回溯一年（共約一百個請求），之後只抓新文章。
  其中 14 個不接受雲端主機連線（標了 `"collect": "local"`），要在自己的電腦上執行
  `python -m pipeline.local_blogs --upload OWNER/REPO`，結果放在 `blog-facts` release 給每日更新讀取；
  Windows 可用工作排程器每月執行一次 `scripts/update-local-blogs.ps1`。
  內文只在記憶體裡找地址、電話、每人費用、是否業配，用完即丟。每次抓取前都重查 robots.txt，
  一旦不允許就停用該站並移除它的文章。
  有的站會把多年前的舊文改成今年的日期重新上架，這種舊文不算近一年的食記。WordPress 的文章編號照建立順序給，改日期不會變：編號比 14 個月前的文章還小、近 14 個月又沒有新照片（要占四分之一或 5 張以上）、內文也沒註明近期再訪的不收。照片的年月看檔名、上傳資料夾或 Flickr 編號，好幾篇共用的橫幅不算。抽查約 5% 的判斷有誤，兩種方向都有；部落客新寫一篇文章講以前的用餐，編號是新的，看不出來，也會收進來。新增來源的條件、看過但排除的站也寫在同一個檔案。
  `--rss-url <RSS>` 可另外臨時加入其他 RSS。

`--fetch-osm`、`--fetch-ptt` 是不帶快取的單次抓取，保留給除錯用。

## 店名抽取與合併規則

- 抽取規則（依信心）：內文「店名：X」標籤 > 標題引號店名 > 地址鄰近 > PTT/RSS 標題結構
  （`[食記] 地區/店名`、`【台北美食】店名｜…`、`店名-地區`）> 菜系尾綴。
  地區名、單獨菜系詞（火鍋/拉麵…）、行銷詞（必吃/推薦…）不算店名。
  PTT 實測格式另有地點前綴與空格分詞：「台北大安 店名 總店 描述…」、
  「台北大安—店名｜…」、「台北 中山 店名 …」、「新北市林口區。店名」皆可抽出店名／分店／行政區；
  商場與車站段（新光三越、捷運站）不當店名。
- 每個候選帶 `rule` 與信心分數；文章已帶 `restaurant_name` 時走既有路徑不覆蓋。
- OSM 合併：不同名但同位置（≤30m）只記錄疑似重複供人工確認，不自動合併；
  新餐廳 id 為 slug + 短 hash（重跑穩定）；行政區由地址判定，抽不到留 null 不猜。
- `--sample` 離線示範含 OSM fixture（`data/sample-osm.json`）：重複合併 1 筆、
  同名遠距分店保留、新增 1 家，餐廳由 6 家變 8 家。

- 同名分店分數並列、又分不出是哪一家時不歸戶（`ambiguous_branch`），不會隨便掛到其中一家。
- 抽出來的名字只剩地名或料理名（「西門」「日本料理」）時不歸戶。

## 已知限制

- 食記約三成五能對到地圖上的店：多數是 OSM 還沒收錄那家店，其餘是標題沒寫店名。
  對不到的仍可在網站搜尋，或用 MCP 的 `search_food_posts` 找到。
- 約四分之一的店有每人費用，其中九成以上是由店型推估的 500 元以下；超過 500 元的多半只在食記裡找得到。
- 業配判斷靠關鍵字與部落格自己的分類，會有漏判。
- PTT 列表頁只有標題和推文數，所以沒有內文摘要；推文數是推減噓，不是分開的推與噓。
- 目前多數店家還沒滿 3 位作者，排行榜可能是空的。
- OSM 由志工維護，會有歇業未更新、缺地址或缺菜系的店。沒有菜系標籤時用店名判斷，詳情頁會註明。
- Google 評分需要自備金鑰，而且店家要先有 `place_id`（見上方 Place ID 對應）。
- GitHub 會在 repo 連續 60 天沒有活動後停用排程，到 Actions 頁重新啟用即可。

## 部署自己的一份

1. Fork 這個 repo，把 `site/app.js` 的 `REPO`、`site/index.html` 頁尾連結，
   `pipeline/collectors/` 裡的 `USER_AGENT`、`taipei_food_mcp/core.py` 的 `SITE` 換成你的。
2. Settings → Pages → Source 選 **GitHub Actions**，再到 Actions 頁啟用 workflow。
3. 手動執行一次 `Build data & deploy site`，之後每天自動更新。

## 貢獻

餐廳校正、食記投稿、程式改進都歡迎，見 [CONTRIBUTING.md](CONTRIBUTING.md)。
授權：程式碼為 MIT（見 [LICENSE](LICENSE)）；`data/doors.json` 與行政區界線含 OpenStreetMap 衍生資料，依 ODbL 1.0。
版本紀錄見 [CHANGELOG.md](CHANGELOG.md)。
