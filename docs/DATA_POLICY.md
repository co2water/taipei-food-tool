# 資料政策

本工具的原則：**散布程式碼，不散布他人的內容。** 每位使用者用工具產生自己的資料集，
repo 內只放可合法再散布的種子資料與範例。

## 各來源處理方式

### OpenStreetMap（餐廳 POI）
- 授權：ODbL。使用與再散布須標註「© OpenStreetMap contributors」並遵守 share-alike。
- Overpass API 請節制頻率（建議每日至多一次全量），並設定可識別的 User-Agent。
- 合併去重時記錄每欄位來源（provenance）與 osm_id；人工策展欄位優先，OSM 只補缺漏。
  前端詳情頁標示 OSM 來源與 ODbL。

### PTT 美食版（Food）
- 禮貌抓取：固定 User-Agent（含專案連結）、請求間隔至少 2 秒、每日增量、不做高頻全站掃描。
- robots.txt（2026-12-15 查）對一般程式允許存取並宣告 `search=yes, ai-train=no, use=reference`，
  但禁止 AI 訓練與 AI 代理類爬蟲。本工具只建立「標題 + 連結」的索引，不用於訓練模型；
  若 robots.txt 改為禁止，應立即停用。
- 只保存：標題、日期、作者 ID、推/噓/→ 計數、原文連結、自寫摘要。
  **不轉載文章全文與推文原文。**
- 只收食記類（食記/心得/推薦）；請益文僅作熱門詢問訊號，不算評論。
- 店名抽取只用標題與摘要文字做規則比對；抽不到進人工審核佇列，不臆測歸戶。
- 文章著作權屬作者；PTT 條款僅授權站內引用，站外使用以連結 + 摘要為限。

### 中文美食部落格（`data/blogs.json`）
- 只保存標題、日期、來源、連結，以及店址、電話、每人費用、是否疑似業配等事實；不保存、不公開內文與照片。
- 加入前逐站確認：robots.txt 允許、站方沒有聲明禁止使用、沒有用防護機制擋下。
  不符合的記在 `rejected`，不繞過。
- 每次抓取前重查 robots.txt；不再允許時自動停用並移除該站文章。
- 用公開 REST API 時一次取 100 篇，請求間隔 2 秒，之後每天只抓新文章。
- 業配/合作文標記並在評分中降權。
- 遵守各站 robots.txt 與使用條款；被要求停止時立即停用該來源。

### 米其林指南（`data/michelin.json`）
- 官網 robots.txt 禁止自動抓取並主張資料庫權利，所以不抓、也不使用官網內容。
- 名單由新聞與部落格的公開報導人工整理，只保存事實：店名、獎項、地址，來源列在檔案的 `meta.sources`。
- 不使用評審評語、照片、標誌或圖示；頁尾註明與米其林沒有合作關係。
- 座標取自「臺北市門牌位置數值資料」（臺北市政府民政局，政府資料開放授權條款第 1 版）。

### Dcard 美食板
- Dcard 用戶使用協議禁止以自動化方式蒐集其他用戶內容，且無公開 API。
- 本工具**不自動蒐集 Dcard 內容、不繞過 Cloudflare**。
- 僅提供外連搜尋入口與人工投稿連結；未來若取得授權，以 plugin 形式接入。

### Google Places（BYOK 選配）
- 使用者自帶 API key（只存瀏覽器 localStorage），詳情頁即時抓評分與最多 5 則評論。
- 不保存、不再散布 Google 回傳的商家資料與評論；repo 內不放任何 Google 資料。
- 顯示時標註作者與來源，並提供 Google 地圖外連。
- Place ID 對應（`pipeline/placeid.py`）：依 Google 條款，**只永久儲存 `place_id`**
  （條款明文允許無限期保存），外加我方產生的對應信心/來源/日期。
  Text Search 候選的名稱/地址/座標/類型只在記憶體中評分，**不落盤**：
  輸出檔與審核佇列都不含 Google 欄位，佇列僅存候選 place_id + 信心 + 我方餐廳資訊。
  pipeline 的 key 只從環境變數 `GOOGLE_PLACES_API_KEY` 讀取，不寫入檔案或 log。
- 地圖圖磚：Leaflet + OpenStreetMap 圖磚（CDN/外部載入），標註
  © OpenStreetMap contributors，遵守 OSM tile usage policy，不預抓/快取圖磚。

### MCP 伺服器
- 只提供網站已公開的資料：標題、事實與連結，並附來源標註；不提供、也不代抓食記內文。
- 說明中要求 agent 把連結交給使用者，而不是自行抓取（PTT 的 robots.txt 不允許 AI 代理抓取）。

### LLM 摘要（BYOK 選配）
- 預設抽取式摘要，零成本、不外送任何文字。
- 選 `--summarize llm`（OpenAI-compatible BYOK）時，已對應文章的標題與
  截斷節錄（標題 300 字、節錄 4,000 字）會送到使用者自己選的服務商，
  受該服務商條款與隱私政策約束；選 `--summarize ollama` 時只送本機服務。
- 不送、不保存文章全文；產出為自寫結構化摘要（prompt 明確禁止抄襲原文
  句子與杜撰未提及的菜色價格），並標示 `summary_source`（AI/抽取式/降級）
  與疑似業配，供讀者核對原文連結。
- API key 只從環境變數 `LLM_API_KEY` 讀取，不寫入檔案、快取、log 或錯誤訊息。
- 本機快取（`data/.cache/`，.gitignore 排除）以文章 URL + 內容 hash + 模型名
  為 key，只存摘要結果與 URL/模型 metadata，不存節錄與 key；勿把快取散布到 repo。

## 下架流程

作者、站方或餐廳業者要求移除連結/摘要時：
1. 開 Issue 或寄信給 maintainer，附原文連結與身分說明。
2. maintainer 於 7 天內移除該條目並回覆；爭議期間先下架再確認。
3. 若來源站要求停止抓取，立即停用該收集器並在 README 公告。

## 隱私

- 無會員系統、不蒐集使用者個資；收藏與 BYOK key 只存使用者瀏覽器 localStorage。
- 不保存推文者/留言者個資（PTT 僅保存公開作者 ID 與計數）。
