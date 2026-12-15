# 貢獻指南

感謝你想幫忙！這個專案靠社群策展維持資料品質，以下是最有幫助的貢獻方式。

## 資料校正（不需寫程式）

- **餐廳資訊錯誤**（搬遷、歇業、標籤誤標、分店混淆）：開 Issue，附店名、正確資訊與來源連結。
- **投稿食記連結**：開 Issue 附文章連結、對應餐廳（含分店）與一句話摘要。
  只接受公開文章連結，不接受轉載全文；業配文請主動標記。
- **Dcard 文章**：僅接受人工投稿連結（本工具不自動蒐集 Dcard 內容）。
- **審核佇列**：`data/review-queue.json` 是低信心對應清單，幫忙確認歸戶非常有價值。

## 程式貢獻

```bash
python3 -m unittest discover -s tests -v   # 先確認測試全過
python3 -m pipeline.build --sample          # sample 建置 smoke test
```

- pipeline 維持零第三方依賴（標準函式庫）；新增依賴請先開 Issue 討論。
- 新收集器請附 fixture 離線測試，不要在測試中發真實網路請求。
- 抓取相關改動必須遵守 [docs/DATA_POLICY.md](docs/DATA_POLICY.md)：限速、標明 UA、不轉載全文。

## Pull Request

- 一個 PR 一件事，說明改了什麼、為什麼、如何驗證。
- 資料檔（seed）改動請附來源；不要提交 Google 資料、文章全文或 API key。
