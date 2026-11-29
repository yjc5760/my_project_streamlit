# 專案筆記

## 2026-10-03 收工

### 完成事項
1. 抽離並整合核心邏輯至 services.py，使 Streamlit 應用與 MCP Server 可以共用選股、畫圖與分析邏輯。
2. 實作 mcp_server.py，透過 stdio 暴露 MCP 工具（選股、籌碼、營收、漲幅排行與個股圖表），供 Antigravity 呼叫。
3. 新增 finmind_client.py 統一管理 FinMind 連線與快取，避免重複實作。
4. 新增 market_calendar.py 判斷台股交易日與非交易日的盤中量能預估邏輯。
5. 新增 tests/ 單元測試目錄並加入 pytest 測試。
6. 更新 README.md 詳細記錄 MCP 安裝步驟與專案架構。

### 下一步
- 測試 MCP Server 透過 Antigravity 的運作是否順暢。
- 根據未來需求擴充新的選股策略或指標。
- 考慮加上 GitHub Actions 自動執行 pytest。

### 踩坑
- 無特殊踩坑，主要為架構解耦與依賴注入的重構。

## 2026-10-09 收工

### 完成事項
1. 於 Streamlit UI 側邊欄新增選股策略（我的選股103、月營收選股）的參數設定介面（Sliders、Checkboxes 等），達成參數動態化。
2. 實作並整合「月營收選股」邏輯，新增自訂比較年份、YoY 下限、及「最新公告月作為基準」的彈性功能。
3. 完善 `services.py` 裡的選股策略與對應的 `revenue_screener.py` 的快取資料處理。
4. 增強了側邊欄連線狀態與盤中交易狀態指示。

### 下一步
- 測試並驗證新加入的選股策略參數動態調整是否穩定。
- 確認在盤中時即時排行榜與量能預估邏輯是否如預期運作。

### 踩坑
- 參數化過程中，需確保 Streamlit session state 在切換選單時能正確保留或同步設定，避免刷新流失設定。


## 2026-10-29 收工

### 完成事項
1. 優化 `scrape_utils.py` 之 `disk_memo` 裝飾器：支援關鍵字參數 (`**kwargs`)，並使用 `inspect.signature` 自動綁定與補全預設引數，讓 `f(code)`、`f(code, 3)` 與 `f(code, years=3)` 等呼叫形式共用同一快取鍵，避免重複抓取。
2. 於 `tests/test_caching.py` 補齊 `disk_memo` 針對關鍵字參數與預設值快取命中的單元測試。

### 下一步
- 持續觀察各爬蟲/分析邏輯使用 `disk_memo` 之命中率與快取效益。
- 檢視是否有其他模組呼叫帶有 kwargs 需要磁碟快取的場景。

### 踩坑
- 無。使用標準函式庫 `inspect.signature` 即可純粹處理參數標準化，不增加額外外部依賴。


## 2026-11-03 收工

### 完成事項
1. **Streamlit UI 模組化拆分**：將龐大的 `streamlit_app.py` 拆解重構，把畫面呈現、側邊欄參數與各選股視圖模組化移入 `views/`（`common.py`、`sidebar.py`、`concentration.py`、`screen103.py`、`revenue.py`、`quality.py`、`ranking.py`、`single_stock.py`），使進入點維持約 100 行清晰路由。
2. **上次成功結果（LKG）雲端備份**：於 `scrape_utils.py` 實作選用的 GitHub Gist 遠端備份與 HMAC 簽章驗證機制，並透過背景線程非同步上傳，解決 Streamlit Cloud 重新部署後本地快取遺失的問題；新增 `tests/test_lkg_remote.py` 測試。
3. **`mcp_output/` 自動清理策略**：新增 `output_retention.py`，支援 HTML 個股圖表（同檔/同種類留最新一份、預設 >30 天清理）、法說會 PDF 重複副本清理與除錯暫存檔清理，並整合至 `mcp_server.py` 啟動與存檔觸發；新增 `tests/test_output_retention.py` 測試。
4. **文件與測試完善**：更新 `README.md` 專案架構、Gist 備份設定與 MCP 清理說明；全量 108 項單元測試皆順利通過。

### 下一步
- 觀察 Streamlit Cloud 與 GitHub Gist 整合之實際運作情況。
- 觀察 MCP Server 長期運作下 `mcp_output/` 檔案清理表現。

### 踩坑
- 無。拆分 views 模組時維持 session state 與函式介面一致性，確保既有行為無縫過渡。


## 2026-11-05 收工

### 完成事項
1. **券商風台股日K線模組 (`kline_chart.py`)**：
   - 實作 Plotly 互動式日K線圖（紅漲綠跌K棒、20EMA/60EMA、分價量橫條、成交量副圖、區間最高/最低標註）。
   - 分價量採用 `layer="below"` 背景矩形，避免覆蓋K棒，並以等寬價格階梯平均分配成交量。
   - 整合 KD(9,3,3) 與 MACD(12,26,9) 技術指標副圖，並支援成交量漲跌上色（`vol_updown`）。
   - 預設提供淺色白底風格（`theme="light"`），並保留暗色主題（`theme="dark"`）。
   - 抓取邏輯串接 `finmind_client.price_history`，成交量自適應單位（股換算為張）。
2. **Streamlit UI 整合**：
   - 於 `views/single_stock.py` 新增「日K線」分頁，支援 3/6 個月區間切換、KD/MACD 副圖自選與成交量著色開關。
   - 共用既有日線快取 `_cached_price_history`，不重複呼叫 FinMind API。
3. **單元測試與交接文件**：
   - 新增 `tests/test_kline_chart.py`（涵蓋分價量守恆、一字線、副圖指標結構與自適應單位等測試）。
   - 更新 `HANDOFF.md` 記錄日K線實作細節與驗證數據（華邦電 2344）。

### 下一步
- 於本機或 Streamlit Cloud 環境目視確認「日K線」分頁互動體驗。
- 評估是否將日K線圖表納入 MCP Server 輸出工具或加入週K/月K線支援。

### 踩坑
- Plotly 雙 X 軸在處理分價量長條時，預設 Bar 圖層會蓋住K棒；改以 `shapes` 矩形且設定 `layer="below"` 解決遮擋問題。
- KD/MACD 技術指標若直接在裁切後的區間計算會因初始暖機不足失真；必須在完整歷史日線上暖機計算完畢後再切片。


## 2026-11-08 收工

### 完成事項
1. **成交量分佈（Volume Profile）與 POC/價值區演算法 (`indicators.py`)**：
   - 實作對數格線分割 (`_vp_edges`) 與日K等權分配矩陣 (`_vp_matrix`)。
   - 實作由 POC 往上下雙向尋優擴張的 70% 價值區演算法 (`_value_area`，產出 POC、VAL、VAH)。
   - 提供即時選股用之 `volume_profile_levels` 與向量化累積回測用之 `rolling_volume_profile`。
   - 實作選股103 第 9 條件 `poc_condition`（收盤距 POC ±3% 內，或位於價值區內且 ≥ POC）。
2. **選股103 參數與結果欄位擴充 (`local_screener.py`)**：
   - `Screen103Params` 增列 `poc_filter`、`poc_lookback`（預設 125 日）、`poc_tol`、`poc_allow_above` 等欄位。
   - 不論加篩是否啟用，結果明細表一律計算並輸出 POC、價值區下緣、價值區上緣及距 POC(%)。
3. **回測系統支援 POC 策略與多版本對照 (`backtest_103.py`)**：
   - 整合第 9 條件，並提供 `poc_versions` 交叉評估（103 原始 8 條件、103+POC、103 核心、POC+103 核心、POC 在低檔等組合）。
4. **Streamlit UI 與 MCP 介面同步**：
   - `views/sidebar.py` 增設 POC 加篩設定元件（開關、3/6/12 個月區間選單、容許範圍 slider）。
   - `views/screen103.py` 說明文字依參數動態顯示。
   - `mcp_server.py` 之 `my_stock_103` 工具新增對應參數支援。
5. **單元測試完備**：
   - 新增 `tests/test_volume_profile.py` 涵蓋手算標竿、守恆性、極端值與滾動回測計算一致性；全量 125 項測試全數 PASS。
6. **日K線整合價值區（VAL / VAH）與 POC 標示 (`kline_chart.py`, `views/single_stock.py`)**：
   - `kline_chart.py` 實作 `value_area()`，依畫面分價量格線精準對齊計算 70% 價值區與 POC。
   - 主圖以半透明橙色色帶標註價值區範圍（VAL～VAH 虛線），以紫色水平線標註 POC；價值區內的分價量以較深灰色對比顯示。
   - 圖表標題列即時顯示 VAH、POC、VAL 數值；支援 CLI `--no-va` 與函式參數 `show_value_area` 開關。
   - Streamlit 個股「日K線」分頁加入「標示價值區 VAH／VAL」切換開關，說明文字同步更新。
   - 新增 `tests/test_kline_chart.py` 之價值區覆蓋率與圖表標記單元測試；全套 127 項測試全數 PASS。

### 下一步
- 執行實際台股歷史數據回測，對照不同 POC 參數與版本對策略勝率、報酬與最大回撤的表現。
- 觀察 Streamlit Cloud 部署後「日K線」價值區標記與 KD/MACD 交互體驗。

### 踩坑
- 長期歷史回測若對每個交易日重複做區間截取與分性格計算效能較差；改用 2D 矩陣 `np.cumsum` 滑動視窗相減，運算效率顯著提升，並需注意相減浮點極小殘差之過濾歸零。
- 日K線分價量為圖面 bins 格線，價值區標示線需精確取用該格邊界（`price ± h/2`），方能與背景灰色分價橫條完全貼齊。



## 2026-11-29 收工（效能優化）

### 完成事項
1. **Streamlit 互動局部重跑（`st.fragment`）**：`views/common.py::render_chart_picker`（各選股頁底部的個股技術分析圖選單）、`views/single_stock.py::render_kline`（日K線的區間／副圖／上色／價值區開關）、`views/concentration.py::_render_concentration_bars`（個股集中度長條圖選單）改為 fragment。切換這些選項時只重跑該區塊，不再整頁重跑（原本每切一次都會重新批次算指標、重畫所有統計圖）。
2. **「上次成功結果」只在真的重新抓取時存檔**：存檔移到 `views/common.py` 的快取函式內（`_save_lkg`），`services.with_lkg` 新增 `save=False`。原本每次畫面重跑都把同一份快取結果重寫進 `.cache/last_good/`（有設 Gist 時還要再算一次雜湊），存檔時間也不是真正的抓取時間。MCP Server 沒有快取層，維持原行為（`save=True`）。
3. **選股103 回測多行程**：`backtest_103.run` 的逐檔迴圈搬成 `_process_stock()`，`run --workers N`（預設自動：核心數 − 1，最多 8）。全市場 1,917 檔在 2 核心環境 98 秒 → 62 秒，核心越多越快；輸出（trades.csv、summary.json、poc_compare.csv）與原版逐位元相同，也和 10/18 既有的 `mcp_output/backtest_103/yahoo/trades.csv` 相同。
4. **修正**：四條件選股表格的「大戶 N 週增減」欄位原本寫死讀「4週增減」，側邊欄把觀察週數調成 4 以外時整欄空白；改為跟著觀察週數。回測寫 summary.json 改用 `with open`（原本沒關檔）。
5. **測試**：新增 `tests/test_views_smoke.py`（AppTest 假資料跑籌碼集中度、選股103、個股查詢三頁，驗證 fragment 選單可操作、LKG 只存一次、失敗時讀回）、`test_run_parallel_matches_serial`、`test_with_lkg_save_false_leaves_saving_to_caller`；全套 133 項 PASS。

### 下一步
- 在本機 `streamlit run streamlit_app.py` 目視確認 fragment 的互動（本次只用 AppTest 驗證，沒有在真實瀏覽器點過）。
- 用 `run --workers` 跑不同 POC 參數（回看 60／125／250、容許範圍）的回測比較。

### 踩坑
- 量測後放棄的項目：`tw_kd`、`_value_area` 的迴圈改寫（整體只快約 3%）、指標結果再加一層快取（單檔只要 2 ms）——效益太小，沒有動核心指標程式。
- 多行程在 Windows 是 spawn：worker 只能依賴傳入的參數（monkeypatch 過的模組變數不會帶過去），所以 `_process_stock` 的資料夾、參數、split／減資表都用引數傳；Linux 也固定用 spawn，避免多執行緒程式 fork 卡死。

