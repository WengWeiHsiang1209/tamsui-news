# 淡水河流域水利圖

- 地圖：https://wengweihsiang1209.github.io/tamsui-news/
- **接手或想一起改進，請先看 [交接說明](交接說明.md)**

## 每小時新聞

GitHub Actions 每小時執行 `fetch_news.py`，抓 Google 新聞與國家災害防救科技中心（NCDR）示警，
只留標題同時提到「淡水河流域地名或河川」與「淹水、豪雨、水位等水利字眼」的項目，存成 `data/news.json`。
地圖桌布直接讀這個檔案，不經過 Claude。

- 手動更新：Actions → 每小時更新新聞 → Run workflow
- 調整關鍵字：改 `fetch_news.py` 最上面的 PLACES、TOPICS、EXCLUDE
- Google 新聞 RSS 限個人、非商業閱讀使用
