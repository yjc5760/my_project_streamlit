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



## 2026-11-29 收工（大盤濾網、三大法人、回測頁）

### 完成事項
1. **大盤濾網回測**（`market_regime.py`、`backtest_103.py`）：依訊號日收盤的大盤狀態分組（季線、月線＞季線、年線、近 20 日漲跌、多頭／盤整／空頭）。指數：全市場等權指數（本機算）＋加權指數（`fetch-index`，FinMind TAIEX）。summary.json 新增「大盤濾網」，trades.csv 新增大盤狀態欄位，另存 bench.csv、market_index.csv。核心交易結果與改動前逐欄相同。
2. **三大法人**（`institutional.py`）：個股頁新增「三大法人」分頁；選股103、四條件選股結果表可附外資／投信 5 日買賣超與連續天數；MCP 新工具 `institutional_flow`。
3. **Streamlit 回測結果頁**（`views/backtest.py`）：側邊欄「回測結果：我的選股103」，讀既有結果；顯示目前大盤狀態與回測中同狀態的表現，選股103 頁也加了這一行。
4. 測試：新增 `test_market_regime.py`、`test_institutional.py`、回測頁與大盤狀態的 AppTest；全套 147 項 PASS（VM 為 Python 3.10／pandas 2.3 環境，未在 pandas 3.0.5 上跑）。

### 回測發現（Yahoo，2019-01～2026-10，3,484 筆；10 日超額＝減去同日全市場等權）
| 訊號日大盤狀態 | 加權指數分組 | 全市場等權指數分組 |
|---|---|---|
| 多頭 | −0.36%（2,052 筆） | −0.68%（1,897 筆） |
| 盤整 | −0.52%（575 筆） | −0.40%（691 筆） |
| 空頭 | −0.63%（857 筆） | −0.01%（896 筆） |
- 兩種指數的結論相反：用加權指數，空頭最差；用等權指數，空頭最好。大盤濾網的效果不穩定。
- 可能原因：等權指數代表中小型股，103 選到的也多是中小型股；中小型股弱勢時反彈策略相對有效，但加權指數跌破季線多半是全面性下跌（2020、2022、2025），反彈策略不管用。
- 即使最好的分組（等權指數在季線下，1,066 筆），10 日超額只有 +0.05%、20 日 +0.56%，沒有明顯優勢。問題在進場訊號本身，不是大盤狀態。
- 「103 + POC、持有 20 日」逐年拆解（poc_trades.csv）：20 日超額 +0.41% 幾乎全來自 2026 年（+6.19%，228 筆）；拿掉 2026 變成 −0.58%。2020～2024 連續 5 年為負，正超額只有 3/8 年。依訊號日叢集 bootstrap 的 95% 區間 [−0.42%, +1.26%] 含 0；去掉最好的 1%（15 筆）就轉負（−0.39%）；超額中位數 −2.38%。原始 8 條件同樣：3/8 年為正，中位數 −2.59%。
- 結論：103（含 POC 版本）沒有穩定的超額報酬，獲利靠少數大漲股與 2026 年的行情。不再繼續調 103 的參數或濾網。

### 下一步
- 修 `portfolio()`：每筆報酬以幾何平均攤成每日報酬再等權平均，會壓縮大賺的交易。實測持有10日每筆算術平均 −0.42%，該方法等效約 −0.85%，投組年化 −31% 高估了虧損。
- 考慮「大盤在季線下才出訊號」，或測更長持有期、移動停利（空頭時 20 日超額為正）。

### 踩坑
- VM 沒有對外網路到 FinMind／Yahoo，加權指數無法在本次抓取；預設的全市場等權指數用回測同一批股票算，不需網路。


## 2026-11-29 收工（投組算法修正、月營收／四條件回測）

### 完成事項
1. **103 投組模擬修正**：改用每筆交易實際的每日還原價報酬（`trade_path`），分「全額等權」與「每筆 1/20 資金」。持有10日年化 −31.1% → 全額等權 −24.0%／每筆 1/20 −11.5%。兩者差距是真實現象：同時持股少的時期每筆平均 −2.45%、持股多的時期 +0.90%，全額等權在訊號少時集中押注。
2. **`revenue_screener.screen_month(年, 月)`**：把選股本體從 `screen_revenue` 拆出，回測與實際選股共用。
3. **`backtest_revenue.py`**：fetch（MOPS 2015/01～、候選股 FinMind 現金流量表，可續抓）＋ run（月調倉回測）。新增 `tests/test_backtest_revenue.py`；全套 153 項 PASS。

### 回測發現（2019-02～2026-10，92 次換股；基準＝全市場等權，年化 17.3%）
| 策略 | 平均檔數 | 年化 | 年化超額 | 月超額 t 值 | 正超額年數 | 最大回撤 |
|---|---|---|---|---|---|---|
| 月營收選股（全部） | 200 | 26.5% | +9.2 | 3.05 | 7/8 | −22.4% |
| ＋② | 27 | 27.3% | +10.0 | 1.58 | 6/8 | −14.7% |
| ＋②③ | 14 | 27.7% | +10.4 | 1.28 | 5/8 | −15.6% |
| 四條件②③④ | 2.9 | 46.3% | +29.0 | 2.06 | 6/8 | −40.4% |
| 月營收前20（最弱月超越前高） | 20 | 38.8% | +21.5 | 3.38 | 8/8 | −23.9% |
| 前20＋均量≥500張 | 20 | 43.7% | +26.4 | 3.58 | 7/8 | −33.8% |
- 月營收選股本身有穩定超額（95% 區間 [0.26%, 1.11%]／月，不含 0）。
- 「最弱月超越前高」有劑量效應：前 20／前 30 都 8/8 年贏，最後 20 檔（勉強過關）≈ 大盤。改用「當月年增」排前 20 也類似 → 不是挑到特定排序的巧合。加流動性濾網不減弱。
- ②③ 只是把檔數變少，超額沒有顯著增加（區間含 0）。
- 四條件靠少數大漲股（長榮 2021 +322%），拿掉最好 18 筆 60 日超額轉負；平均 2.9 檔、回撤 −40%；且 25% 的 ②③ 候選股缺現金流資料（FinMind 額度用完，尚有 151 檔未抓）。
- 已試約 6 種排名變體（多重比較），結論以「多種排序都一致」為主要依據。

### 下一步
- 重跑 `backtest_revenue.py fetch` 補完 151 檔現金流量表，再 `run` 確認第 ④ 關。
- ~~把「前 20＋均量濾網」做成選股頁的預設視圖；Streamlit 回測頁加上月營收回測~~（已完成，見下）

### 踩坑
- spawn 多行程不能從 stdin 執行的腳本啟動（需 `if __name__ == "__main__"`）。
- device VM 的背景程序在指令結束時會被終止；長回測要在前景跑（約 2 分鐘）。

### 補充（同日）：回測驗證版上線
- `services.rank_revenue`＋`REV_TOP_N=20`、`REV_MIN_VOL_LOTS=500`：選股頁、MCP、回測共用同一組設定（`backtest_revenue.py` 改為從 services 讀）。
- 月營收選股頁預設「回測驗證版」，可調 N／均量或切回全部；頁面顯示回測摘要一句。`stock_analyzer` 指標新增 `avg_vol_20`。
- MCP `monthly_revenue_pick` 新增 `top_n`、`min_volume_lots`，回傳 `backtested_view`。
- 側邊欄「回測結果：月營收選股」頁（`views/backtest.py::display_revenue_backtest`）。全套 156 項 PASS。
- 注意：回測假設每月 11 日後第一個交易日換股；月中才看選股頁時，均量與股價都和換股日不同。

### 補充（同日）：換股清單、持有期與出場
- 換股日／均量基準統一到 `services`（`revenue_cutoff`、`revenue_rebalance_date`、`vol20_lots_asof`），回測、選股頁共用。選股頁 20 日均量改為換股日以前 20 日（原本用最新 20 日）。
- 月營收頁「換股清單」：`services.previous_ranked`＋`rebalance_list`（按鈕產生，上月名單快取 6 小時）。11 日前打開會提醒營收未全部公告。
- 修正：`rank_revenue` 遇到重複 index 會出錯（改為先 reset_index）；`st.rerun(scope="fragment")` 在整頁執行時會報錯，改成不需 rerun。
- 持有期與出場（前20＋均量，2019-04～2026-10、90 期）：
  | 版本 | 年化 | 年化超額 | t | 正超額年數 | 回撤 | 月換手 |
  |---|---|---|---|---|---|---|
  | 每月換股（現行） | 42.1% | +25.7 | 3.47 | 7/8 | −33.8% | 29% |
  | 持有 2 個月 | 30.1% | +13.7 | 2.81 | 6/8 | −39.4% | 21% |
  | 持有 3 個月 | 22.0% | +5.7 | 2.36 | 3/8 | −38.6% | 18% |
  | 緩衝：跌出前 40 才賣 | 41.5% | +25.2 | 3.38 | 7/8 | −31.3% | 22% |
  | 停損 10% | 31.1% | +14.7 | 2.31 | 6/8 | −31.8% | 51% |
  | 停損 15% | 33.3% | +16.9 | 2.56 | 7/8 | −32.7% | 40% |
  - 訊號衰退快：每月換股最好，持有越久超額越少。停損傷害報酬（砍掉之後反彈的股票、換手大增）。
  - 緩衝規則和每月換股幾乎打平，換手少 7 個百分點、回撤略小 → 實務上可考慮。
- 全套 163 項 PASS。

### 補充（同日 14:00）：第④關現金流資料補齊（572 檔全抓）
- 四條件（②③④）：年化 46.3% → 34.2%、年化超額 +29.0 → +16.9、t 2.06 → 1.42、95% 區間 [−0.48%, 3.58%] 含 0、正超額 5/8 年，平均 3.7 檔、回撤 −40.9%。原本較好的數字部分來自缺資料（缺現金流視為未通過，少了 25% 候選）。結論：④ 沒有穩定增加優勢，不採用。
- 排名版不受影響（不用現金流）。依大盤狀態，「前20＋均量」在加權指數多頭／盤整／空頭的月超額都是正的（+2.34／+0.84／+1.42%），不需要大盤濾網。


## 2026-11-30 收工

### 完成事項
1. **MOPS 月營收抓取防護 (`revenue_screener.py`)**：
   - `_fetch_mops_file` 新增重試機制（預設 3 次，含退避延遲）與內容驗證（確認回應含「營業收入統計表」標題），避免被限流或安全性頁面誤判為無資料而快取 30 分鐘。
   - `fetch_mops_month` 改為任一檔案抓取失敗即整月失敗並拋出 `ScreenerError`，不回傳缺漏資料也不寫入快取。
2. **回測結果打包進版控供 Streamlit Cloud 顯示 (`publish_backtests.py`, `views/backtest.py`, `backtest_results/`)**：
   - 新增 `publish_backtests.py`：將本機 `mcp_output/` 內的 `backtest_103` 與 `backtest_revenue` 結果複製並壓縮為 `.csv.gz`（`mtime=0`）至 `backtest_results/`。
   - 更新 `views/backtest.py`：優先讀取本機 `mcp_output/`，無本機結果時改讀 `backtest_results/`，並支援讀取 `.csv.gz`。
   - 產出並準備提交 `backtest_results/`（含 `backtest_103` 各版本與 `backtest_revenue`）。

### 下一步
- Commit 並 Push 本次變更後，於 Streamlit Cloud 確認「回測結果」頁面可正常讀取 `backtest_results/`。
- 觀察 MOPS 月營收抓取在月初公告尖峰時的重試與錯誤提示表現。

### 踩坑
- MOPS 若回傳限流或安全性提示頁（HTTP 200 但非營收彙總表），舊版會直接解析為空表並快取；需檢查頁面標題字串才能區分「尚未公告」與「異常回應」。

### 補充（同日）：MOPS 應公告月份空表防呆
- `revenue_screener.py` 新增 `should_be_published`（次月 13 日起應已公告）與 `_fetch_market`，若應公告月份任一市場回傳空白則重試一次，仍空即拋出 `ScreenerError`（避免誤判缺月並快取）。
- `backtest_revenue.py` 的 `fetch_mops_history` 改為捕捉 `ScreenerError` 後印出並跳過該月，不中斷其餘月份抓取。

### 補充（同日）：移除無效 MOPS 主站備援並強化重試
- 實測新版 `mops.twse.com.tw` 之 `/nas/` 與 `/nas/STR/` 一律回 404，ajax 查詢回安全性頁面；`revenue_screener.py` 與 `earnings_materials.py` 改為僅用 `mopsov.twse.com.tw`，避免備援 404 誤判為缺月或白打請求。
- `revenue_screener.py` 調整重試為 4 次（2/4/6 秒退避）並新增 `_problem_text` 彙整錯誤訊息；`earnings_materials.py` 新增 `_blocked` 判斷安全性／限流頁與 PDF 下載 5xx／連線失敗重試；同步更新 `tests/test_earnings_materials.py`。

### 補充（同日）：月營收快照進版控供 Streamlit Cloud 使用
- 解決 Streamlit Cloud 主機常在 MOPS TLS 握手被擋（`SSLV3_ALERT_HANDSHAKE_FAILURE`）的問題：
  - `publish_backtests.py` 擴充產出 `data/mops_revenue/<年>.csv.gz`（2016 年起至最新應公告月份），並支援 `--revenue-only` 參數。
  - `revenue_screener.py` 新增快照讀取（`snapshot_month`、`MOPS_SNAPSHOT=0` 可停用）與 `fetch_mops_month_live` 分離；`find_latest_month` 當最新月份連不上 MOPS 時改退回快照最新月份並在 `notes` 註明。
  - `backtest_revenue.py` 改用 `fetch_mops_month_live` 確保歷史回測抓即時資料；更新 `README.md` 說明與每月 13 日後更新流程；新增 `tests/test_mops_snapshot.py`。


## 2026-12-01 收工

### 完成事項
1. **月營收選股「動能分數（0～4 分）」模組 (`momentum_score.py`, `tests/test_momentum_score.py`)**：
   - 實作選股頁與回測共用之 `momentum_features`（近 60 日出現日 KD 高檔鈍化、週 K 向上、I 值 2/3 多頭排列、收盤突破 125 日價值區上緣 VAH，各 1 分），一律只取換股基準日以前最近 `LOOKBACK=190` 根日線，確保雲端與回測一致。
   - 新增 `tests/test_momentum_score.py` 單元測試。
2. **動能分數回測與發布 (`backtest_momentum_score.py`, `publish_backtests.py`, `backtest_results/backtest_momentum_score/`)**：
   - 新增 `backtest_momentum_score.py`，對月營收前 20／前 40＋均量候選池進行動能分數排序與門檻版月調倉回測，結果打包進 `backtest_results/backtest_momentum_score/`（`summary.json`、`summary.csv.gz`、`yearly.csv.gz`、`curves.csv.gz`）。
3. **Streamlit 頁面整合 (`views/revenue.py`, `views/backtest.py`, `tests/test_views_smoke.py`, `README.md`)**：
   - `views/revenue.py` 新增動能分數欄位與「依動能分數再取 M 檔（預設 8）」選股方式切換（含換股清單同步套用）。
   - `views/backtest.py` 於月營收回測頁最下方新增「動能分數版」區塊。
   - 更新 `tests/test_views_smoke.py` 與 `README.md`。

### 下一步
- Commit 並 Push 本次變更後，於 Streamlit Cloud 確認月營收選股頁動能分數與回測結果頁「動能分數版」顯示正常。
- 確認是否要將實驗回測腳本（`backtest_kd_stall_pullback.py`、`backtest_weekly_kd.py`、`backtest_revenue_stall_filter.py`、`backtest_stall_x_revenue.py`）納入版控或保留於本機。

### 踩坑
- 無；確保選股頁與回測共用 `momentum_score.momentum_features` 且限制只取基準日前 `LOOKBACK` 根日線，避免雲端資料長度差異導致分數不一致。


## 2026-12-03 收工

### 完成事項
1. **月營收每月換股計畫共用邏輯 (`services.py`, `tests/test_services.py`)**：
   - 新增 `revenue_rebalance_day` 與 `revenue_rebalance_plan`，整合「前 `top_n`（20 檔）＋20 日均量（≥500 張）→ 依動能分數取 `mom_n` 檔」與上月名單比對（買進／續抱／賣出），並以換股基準日（或 `today`）以前之日線計算。
   - 於 `tests/test_services.py` 新增換股計畫與換股日跳過週末之單元測試。
2. **MCP 工具擴充 (`mcp_server.py`, `README.md`)**：
   - 新增 `revenue_rebalance` MCP 工具，回傳本月換股買進／續抱／賣出清單、換股日與前一收盤價，並於未達公告截止日（11 日）或使用快取時附上提醒。
3. **每月換股自動通知排程 (`rebalance_notify.py`, `.github/workflows/rebalance.yml`, `README.md`)**：
   - 新增 GitHub Actions 排程（台北時間每月 11～14 日 07:43 執行，支援 `workflow_dispatch` 手動強制測試），於換股日計算「前 20 依動能分數取 10 檔」清單並自動開立 Issue `@` 擁有者發送通知信。
   - 更新 `README.md` 補充排程通知與 `revenue_rebalance` 工具說明。

### 下一步
- Commit 並 Push 後，至 GitHub Actions 手動觸發 `rebalance-notify`（`workflow_dispatch`）驗證 Issue 產生與通知信是否正常，並視需要於 Repo Secrets 設定 `FINMIND_API_TOKEN`。
- 於有 `pytest` 的環境執行 `pytest` 確認全套測試通過（本機目前環境未安裝 `pytest`）。
- 確認其他未追蹤檔案（`backtest_103_filters.py`、`backtest_volume_filter.py`、PDF 參考檔等）是否保留於本機或另行處理。

### 踩坑
- 無特殊踩坑；排程端設定 `DISABLE_DISK_MEMO=1` 避免無狀態 runner 殘留快取問題，計算失敗時仍產出通知檔避免靜默失敗被誤判為無須換股。



