# Changelog

版本標記：`pipeline/__init__.py` 的 `__version__`，發版時同步更新本檔並打 git tag（`vX.Y.Z`）。

## [0.1.0] - 2026-12-15

首個開源版本，包含：

- 真實建置 `--live`：台北市約 1.4 萬家店、PTT 近一年食記，帶快取與失敗沿用上一版。
- 由座標判定行政區；菜系標籤統一並以店名補缺；同名分店無法判斷時不歸戶。
- 網站重新設計：分頁列表、標記聚合地圖、店家固定網址、深色模式。

- 資料管線（Python 標準函式庫，零第三方依賴）：OSM Overpass、PTT 美食版
  （禮貌限速、食記過濾、台北範圍判定）、RSS/Atom 三個收集器。
- 店名抽取（規則式、信心分數、停用詞防護）與實體對應（正規化、相似度、
  分店判定、審核佇列）；OSM POI 合併去重（距離/地址、provenance）。
- 評分：部落格 55% / PTT 20% / 社群策展 25%，貝葉斯收縮、新鮮度衰減、業配降權。
- Google Place ID 對應（只存 place_id）與前端 BYOK 即時抓取（評分/最多 5 則評論）。
- 摘要：抽取式預設零成本；LLM BYOK（OpenAI-compatible）與本機 Ollama 選配，
  含快取與逐篇失敗降級。
- 靜態前端：搜尋/篩選/排序/排行榜、Leaflet + OSM 地圖、店家詳情、
  Dcard 外連搜尋、收藏 localStorage；無建置步驟。
- GitHub Actions：CI（Python 3.10–3.12）與每日排程建置部署 GitHub Pages。
- 資料政策文件與真實抓取驗證紀錄（`docs/`）。
