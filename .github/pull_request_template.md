## 改了什麼

<!-- 一個 PR 一件事：改動內容與原因 -->

## 如何驗證

- [ ] `python3 -m unittest discover -s tests` 全過
- [ ] `python3 -m pipeline.build --sample` 建置正常

## 資料政策檢查（涉及收集/資料時）

- [ ] 未提交 Google 資料、文章全文或 API key
- [ ] 新收集器有 fixture 離線測試、限速與 UA 標示
