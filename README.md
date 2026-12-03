# 台股分析儀 (Taiwan Stock Analyzer)

以 [Streamlit](https://streamlit.io/) 建置的台股選股與技術分析儀表板。選股條件全部在本機計算，資料來自證交所、櫃買中心、公開資訊觀測站與 FinMind，不需要 Goodinfo Cookie。

---

## 功能

### ⭐ 我的選股103（本機計算）

等同 Goodinfo「我的選股103」的 8 個條件，已於 2026-10-02 實測和 Goodinfo 結果一致：

1. 紅K棒幅 2.5%～10%
2. 成交張數 5,000～900,000 張
3. 季線乖離 -5%～+5%
4. 週K值 0～50
5. 週K值向上
6. 月線 < 季線（空頭排列）
7. 日K > 日D
8. 今日量 > 1.3 × 昨日量

- 粗篩：證交所＋櫃買中心每日收盤行情（條件 1、2、8）
- 細篩：候選股逐檔抓 FinMind 日線（條件 3～7）
- 櫃買中心只提供最新一天的行情，上櫃股的條件 8 改用 FinMind 日線判斷
- 條件可在側邊欄調整

### 📈 月營收選股（本機計算）

今年每個月都創同期新高（今年 1 月～當月逐月檢查）：

1. 每個月的單月營收都高於過去 4 年同月份的最高值（例：2026 年各月 > 2022～2025 同月最高）
2. 每個月的單月營收年增率都 > 0%

- 資料來源：公開資訊觀測站「每月營業收入彙總表」（上市／上櫃、含 KY），不需 FinMind
- 「當月」為全市場最新有公告的月份（例：10 月初為 9 月），還沒公告的公司不會入選
- 過去年份沒有資料（例如當時尚未上市）的不列入比較
- 結果依「最弱月超越前高(%)」排序：今年各月中領先歷年同月最高值幅度最小的那個月
- **預設顯示「回測驗證版」**：依最弱月超越前高排序、跳過 20 日均量 < 500 張的，取前 20 檔（`backtest_revenue.py` 回測 2019～2026 的設定；N 與均量門檻可在頁面調整，也可切換成「全部符合條件」）
- 20 日均量和回測一樣用換股日（資料月份次月 11 日起第一個交易日）以前的 20 個交易日；11 日以前打開時提醒當月營收尚未全部公告
- **換股清單**：和上一個月的回測驗證版名單比較，列出買進／續抱／賣出與兩個月的排名
- **動能分數（0～4 分）**：近 60 日日 KD 高檔鈍化、週 K 向上、I 值 2／3（多頭排列）、收盤突破 125 日價值區上緣，各 1 分；只用換股基準日以前的日線。「選股方式」可切換成**依動能分數再取 M 檔**（預設 8；同分依最弱月超越前高），換股清單也改用同一套。回測 2019-04～2026-10（`backtest_momentum_score.py`）：前 20 依分數取 8 檔年化 59.3%、最大回撤 −27.9%，前 20 全買 42.1%、−33.8%；換手率約加倍（每月 57% vs 29%）。預設仍是前 20 全買，建議先並列觀察
- 個股逐月診斷：`python revenue_screener.py --diag 2344`
- 條件可在側邊欄調整

### 📊 1日籌碼集中度選股

爬取籌碼集中度排行，篩選 5 日 > 10 日 > 20 日集中度、且 10 日均量達門檻的股票。

### 🚀 漲幅排行榜（上市／上櫃）

爬取 Yahoo 股市漲幅排行，依股價、漲幅、預估成交量（盤中依時間換算）篩選後做技術分析。

### 🔍 個股查詢

輸入代碼或名稱，顯示：

- **技術分析圖**：K 線、均線、成交量、KD、乖離率、階梯訊號、MACD、WMA
- **月營收趨勢圖**：近 3 年單月營收與去年同期比較（FinMind）
- **大戶持股變化圖**：近 12 週 400 張以上大股東持股比例
- **三大法人**：外資、投信、自營商今日／近 5 日／近 20 日買賣超與連續買賣超天數、外資持股比、近 20 日買超占股本；收盤價＋累計買賣超＋每日買賣超圖（FinMind）

選股103、四條件選股的結果表可開啟「附三大法人」（外資／投信近 5 日買賣超、連續天數；超過 40 檔預設關閉）。

### 🧪 回測結果：月營收選股

讀取本機 `backtest_revenue.py run` 的結果：各層級（月營收 → ＋② → ＋②③ → 四條件、排名前 20、前 20＋均量）月調倉績效、淨值曲線、逐年報酬、穩健性、固定持有 20／60 日、大盤狀態分組、每月入選明細。最下方「動能分數版」讀 `backtest_momentum_score.py` 的結果（依分數取 N 檔、分數門檻等版本，含前／後半期間）。

### 🧪 回測結果：我的選股103

讀取本機 `backtest_103.py run` 的結果（不在畫面上跑回測）：固定持有天數與超額報酬、**大盤濾網**（依訊號日收盤的大盤狀態分組：季線、月線＞季線、年線、近 20 日漲跌，以及多頭／盤整／空頭）、大盤指數與每月訊號報酬圖、出場規則、逐年表現、條件拆解、POC 比較、交易明細。
頁面上方顯示目前大盤狀態（加權指數，FinMind）與回測中同狀態的表現；選股103 頁也會顯示這一行。
`mcp_output/` 不進版控，所以 Streamlit Cloud 上這一頁沒有資料。

### 共通機制

- **KD 指標**：採台灣慣用的遞迴式 KD（9 期，與 Goodinfo 相同），程式在 `indicators.py`
- **失敗不快取**：任何抓取失敗都不會被快取，重新按一次即可重試
- **局部重跑**：個股技術分析圖選單、日K線的區間／副圖選項、個股集中度選單都是 `st.fragment`，切換時只重畫該區塊，上方的選股結果與統計圖不會重算
- **上次成功結果**：資料源暫時故障時，改顯示上次成功的結果並標註時間（存於 `.cache/last_good/`）。Streamlit Cloud 重新部署後本機檔案會清空，可選用 GitHub Gist 備份，見下方「上次成功結果的雲端備份」
- **錯誤分類**：爬蟲失敗時會標示「連線問題／被網站阻擋／網頁改版／沒有資料」

---

## 程式架構

| 模組 | 功能 |
|---|---|
| `streamlit_app.py` | 進入點：側邊欄按鈕、功能分派（約 100 行） |
| `views/` | 各功能畫面：`common.py`（快取包裝、上次成功結果、K/D/I 數字欄位、個股圖元件）、`sidebar.py`（篩選參數）、`concentration.py`、`screen103.py`、`revenue.py`、`quality.py`、`ranking.py`、`single_stock.py` |
| `services.py` | 選股流程共用邏輯（篩選規則、批次分析、上次成功結果）；Streamlit 與 MCP 共用 |
| `mcp_server.py` | MCP Server：把選股與個股分析開放給 Antigravity 等 AI 工具 |
| `local_screener.py` | 我的選股103（粗篩＋細篩），可獨立執行；細篩日線會保留給後續算指標、畫圖 |
| `revenue_screener.py` | 月營收選股，可獨立執行 |
| `indicators.py` | 共用技術指標（台灣遞迴 KD） |
| `momentum_score.py` | 月營收選股的動能分數（選股頁與 `backtest_momentum_score.py` 共用同一個函式） |
| `stock_analyzer.py` | 個股技術指標與圖表；指標與畫圖分開（批次只算指標） |
| `finmind_client.py` | FinMind 共用連線：共用 Session、額度用完立即停止、錯誤分類 |
| `market_calendar.py` | 台股交易日曆（證交所休市日）與盤中判斷 |
| `stock_information_plot.py` | 月營收趨勢圖、大戶持股變化圖 |
| `institutional.py` | 三大法人買賣超、外資持股比：整理、摘要訊號、圖表（個股頁、選股表、MCP 共用） |
| `market_regime.py` | 大盤狀態（季線／年線／多空三態）、全市場等權指數、加權指數抓取；回測的大盤濾網與目前大盤狀態 |
| `concentration_1day.py` | 籌碼集中度爬蟲與篩選 |
| `yahoo_scraper.py` | Yahoo 漲幅排行爬蟲（含備援解析）與盤中預估量因子（非交易日為 1） |
| `scrape_utils.py` | 爬蟲錯誤分類、上次成功結果存取（含選用的 Gist 遠端備份） |
| `output_retention.py` | `mcp_output/` 自動清理規則（MCP Server 啟動時與每次存檔後執行） |
| `tests/` | pytest 單元測試（不連網）：`pip install -r requirements-dev.txt` 後執行 `pytest` |

---

## 安裝與執行

```bash
git clone https://github.com/yjc5760/my_project_streamlit.git
cd my_project_streamlit
pip install -r requirements.txt
streamlit run streamlit_app.py
```

套件版本已固定在 `requirements.txt`，升級前請先在本機測試。

### Secrets

在 `.streamlit/secrets.toml` 或 Streamlit Cloud 的 Secrets 設定：

```toml
FINMIND_API_TOKEN = "你的 FinMind token"
```

沒有 token 也能執行，但 FinMind 匿名存取有請求上限，選股103 的細篩與個股圖表可能失敗。

### 上次成功結果的雲端備份（選用）

Streamlit Cloud 重新部署或休眠喚醒後，`.cache/last_good/` 會被清空，資料源故障時就沒有上次結果可顯示。
設定以下兩個 Secrets 後，每次抓取成功會在背景備份一份到你自己的私人 GitHub Gist；本機沒有存檔時才會去讀。

1. 到 <https://gist.github.com> 建立一個 **Secret gist**（內容隨意，例如檔名 `README.md`、內容 `lkg`），網址最後那串就是 Gist ID。
2. 到 GitHub Settings → Developer settings → Personal access tokens（classic）建立 token，**只勾 `gist`**。
3. 在 Streamlit Cloud 的 Secrets 加入：

```toml
LKG_GIST_ID = "你的 Gist ID"
LKG_GITHUB_TOKEN = "ghp_xxx"
```

- 沒設定時行為和以前完全一樣。
- 資料沒變就不重傳；上傳在背景執行，不影響畫面速度。
- 每份備份以 token 做 HMAC 簽章，讀取時驗證，簽章不符（token 換過或內容被改）就當作沒有備份。

---

## 命令列工具

```bash
# 我的選股103
python local_screener.py                          # 最新交易日
python local_screener.py --date 2026-10-02        # 指定日期（上櫃部分僅支援最新交易日）
python local_screener.py --diag 5328,8086         # 逐條件診斷指定股票
python local_screener.py --detail detail.csv      # 輸出所有候選股明細

# 月營收選股
python revenue_screener.py
python revenue_screener.py --diag 2402,6712       # 逐條件診斷＋歷年同月營收前 6 名
```

---

## 每月換股通知（GitHub Actions）

`.github/workflows/rebalance.yml` 每月 11～14 日台北時間 07:43 執行 `rebalance_notify.py`：當天是換股日（11 日起第一個交易日）才算出「前 20 依動能分數取 10 檔」的買進／續抱／賣出，開一則 Issue 並 @ 擁有者，由 GitHub 寄通知信。全部在雲端執行，不需要本機電腦。
- 測試：Actions 頁 → rebalance-notify → Run workflow（預設 force，不是換股日也會產生）。
- 建議在 repo 的 Secrets 設 `FINMIND_API_TOKEN`（沒設也能跑，額度較低）。
- 抓不到最新月營收時，Issue 標題會有 ⚠️ 並註明用的是哪個月的舊資料。

## MCP Server（給 Antigravity 等 AI 工具呼叫）

`mcp_server.py` 把側邊欄的功能開放成 MCP 工具（另有 `drawdown_backtest`、`earnings_call_materials` 等只有 MCP 版），在本機以 stdio 執行。Streamlit Cloud 只執行 `streamlit_app.py`、只安裝 `requirements.txt`，不受影響。

| 工具 | 對應功能 |
|---|---|
| `concentration_pick` | 1日籌碼集中度選股（可附日 KD／I 值） |
| `my_stock_103` | 我的選股103（本機計算），8 個條件皆可傳參數 |
| `monthly_revenue_pick` | 月營收選股；另回傳 `backtested_view`（回測驗證版：最弱月超越前高前 `top_n` 檔、20 日均量 ≥ `min_volume_lots` 張；`top_n=0` 不算） |
| `revenue_rebalance` | 月營收每月換股清單：前 `top_n`＋均量 → 依動能分數取 `mom_n` 檔（預設 10），和上月同規則名單比較，回傳買進／續抱／賣出、換股日、前一收盤價 |
| `gain_ranking` | 漲幅排行榜，`market` = 上市／上櫃 |
| `stock_analysis` | 個股分析：K、D、I 值，三張圖另存成 `mcp_output/*.html` |
| `quality_pick` | 四條件選股：月營收選股 → ② 營收 YoY 不減速 → ③ MA5、MA10 > MA20 → ① 大戶（>400 張）持續增加 → ④ 營業現金流 TTM 連續上升；回傳各關通過檔數與每檔卡關原因 |
| `institutional_flow` | 三大法人買賣超：外資、投信、自營商今日／5 日／20 日與連續天數、外資持股比、買超占股本、signals；可另存圖表 HTML |
| `drawdown_backtest` | 回檔門檻回測（還原股價）：自 60 日高點回檔 10／15／20／25% 買進、持有 60 日的勝率、中位數、最差報酬、最大浮虧，並和任選一天買進的基準比較 |
| `financial_snapshot` | 季報指標表：營收、毛利率、營益率、淨利率、EPS 的本季值與 QoQ／YoY、近 8 季趨勢；附業外占比與現金轉換率警示 |
| `earnings_call_materials` | 法說會簡報：查公開資訊觀測站法人說明會一覽，下載最近幾次中文簡報 PDF 到 `mcp_output/` 並抽出文字（需 `pypdf`） |

安裝（Windows，獨立虛擬環境，不影響原本的環境）：

```cmd
cd C:\Users\yjc57\Downloads\my_project_streamlit
python -m venv .venv-mcp
.venv-mcp\Scripts\pip install -r requirements-mcp.txt
```

接著把 `mcp_config.example.json` 的內容合併進 Antigravity 的全域設定 `~/.gemini/config/mcp_config.json`，然後在 Antigravity 的 MCP 管理面板重新載入。
FinMind token 會自動讀取 `.streamlit/secrets.toml`；也可以在設定檔的 `env` 加入 `FINMIND_API_TOKEN`。

注意：
- 不要把 `mcp` 加進 `requirements.txt`。
- 共用模組裡的 `print()` 已在 `mcp_server.py` 導向 stderr，不會干擾 MCP 協定。

### `mcp_output/` 自動清理

MCP Server 啟動時、以及每次存圖或下載法說會簡報後，會依 `output_retention.py` 的規則清理：

- 個股圖表 HTML：同一檔、同一種圖只留最新一份；超過 30 天的刪除（環境變數 `MCP_OUTPUT_KEEP_DAYS` 可調，`0`＝不依天數刪）
- 法說會 PDF：不設期限，只刪同一份簡報重複下載的副本
- 除錯用 `_mops_*.html`：7 天
- `backtest_103/`、`plotly.min.js` 等其他檔案不動

手動預覽會刪哪些：`.venv-mcp\Scripts\python output_retention.py --dry-run`

## 資料來源

| 資料 | 來源 |
|---|---|
| 上市每日行情 | 臺灣證券交易所 |
| 上櫃每日行情 | 證券櫃檯買賣中心 |
| 月營收彙總 | 公開資訊觀測站（過去月份讀進版控的快照 `data/mops_revenue/`，見下） |
| 個股日線、月營收圖 | [FinMind](https://finmindtrade.com/) |
| 籌碼集中度 | peicheng 籌碼集中度排行 |
| 漲幅排行 | Yahoo 奇摩股市 |
| 大戶持股 | norway.twsthr.info |

本工具僅供研究參考，不構成任何投資建議。

## 我的選股103 回測

`backtest_103.py` 用和 `local_screener` 完全相同的 8 個條件逐日回測（測試保證與 `evaluate_103` 一致）。
投組模擬用每筆交易實際的每日還原價報酬計算，分「全額等權」（資金每天平均分給所有部位）與「每筆 1/20 資金」兩種（`equity.csv` 為淨值曲線）。

```
.venv-mcp\Scripts\python backtest_103.py fetch   # 抓 2018-06 起全市場日線到 .cache/bt103/（約 3 小時，可中斷續抓）
.venv-mcp\Scripts\python backtest_103.py run     # 離線回測，結果在 mcp_output/backtest_103/（trades.csv、summary.json）
```

隔日開盤進場、扣來回 0.585% 成本、報酬用還原價；比較固定持有天數、停損停利規則、全市場基準，並逐一拿掉條件看貢獻。
`run` 預設用多核心平行計算（自動取 CPU 核心數 − 1，最多 8 個行程）；`--workers N` 可指定行程數，`--workers 1` 為不平行。結果與行程數無關（測試保證逐位元相同）。
已知偏誤：股票池為目前仍上市櫃的普通股（存活者偏誤）。

### 大盤濾網

每次 `run` 都會依「訊號日收盤」的大盤狀態把交易分組（隔日才進場，沒有用到未來資料），寫進 summary.json 的「大盤濾網」，trades.csv 也會多出大盤狀態欄位：

- 濾網：大盤在季線上、月線＞季線、在年線上、近 20 日上漲（各自比較符合／不符合）
- 三態：多頭＝收盤＞季線且月線＞季線；空頭＝收盤＜季線且月線＜季線；其餘為盤整
- 指數：**全市場等權指數**（回測股票池每日還原報酬等權平均，不需網路）一定會算；先執行下面的指令抓**加權指數**，重跑 `run` 就會兩種都算，trades.csv 的大盤狀態改用加權指數

```
.venv-mcp\Scripts\python backtest_103.py fetch-index   # 加權指數到 .cache/bt103/taiex.csv（需網路，幾秒）
.venv-mcp\Scripts\python backtest_103.py run --source yahoo
```

另輸出 `bench.csv`（每日全市場基準報酬）、`market_index.csv`（大盤指數），給 Streamlit 回測頁使用。
`poc_trades.csv`：POC 比較中訊號數不超過 2 萬筆的版本（如「103 原始 8 條件」「103 + POC」）的逐筆報酬與同日基準，供逐年／集中度分析。


## Streamlit Cloud 用的資料（本機產生、進版控）

Streamlit Cloud 的主機常被公開資訊觀測站在 TLS 握手就擋掉（`SSLV3_ALERT_HANDSHAKE_FAILURE`），而回測結果只在本機產生，所以這兩份資料由本機放進版控：

```
.venv-mcp\Scripts\python publish_backtests.py                # 回測結果＋月營收快照
.venv-mcp\Scripts\python publish_backtests.py --revenue-only # 只更新月營收快照
```

- `data/mops_revenue/<年>.csv.gz`：2016 年起每月的上市櫃營收彙總表。選股時快照有的月份直接讀，沒有的才即時連 MOPS；最新月份連不上時退回快照最新月份並在畫面上註明。**每月 13 日後跑一次 `--revenue-only` 並 commit**，雲端才有新月份。來源優先用 `backtest_revenue.py fetch` 的本機快取，沒有才即時抓。設 `MOPS_SNAPSHOT=0` 可停用快照。
- `backtest_results/`：「回測結果」頁面讀的回測輸出（本機有 `mcp_output/` 時優先讀本機）。

## 月營收／四條件選股回測

`backtest_revenue.py` 以月為單位回測月營收選股與四條件選股（選股呼叫 `revenue_screener.screen_month`，和實際選股同一個函式）。

```
.venv-mcp\Scripts\python backtest_revenue.py fetch   # 2015 起的月營收彙總表＋候選股現金流量表到 .cache/bt_rev/（需網路；FinMind 額度用完就停，重跑續抓）
.venv-mcp\Scripts\python backtest_revenue.py run     # 離線回測，結果在 mcp_output/backtest_revenue/（summary.json、monthly.csv、picks.csv）
```

- 換股日＝資料月份次月 11 日起第一個交易日，開盤買進、持有到下次換股；每月等權，依持股變動扣成本（買 0.1425%、賣 0.4425%）。開盤漲停買不到。
- 不偷看未來：③ 均線用換股日前一交易日收盤；④ 只用已過法定公告期限的季報（Q1 5/15、Q2 8/14、Q3 11/14、年報隔年 3/31）。
- 比較層次：月營收選股 → ＋② → ＋②③ → ＋②③④，以及排名版「最弱月超越前高」前 20 檔、前 20＋20 日均量 ≥ 500 張。
- **① 大戶持股無法回測**（歷史週資料需 FinMind Backer 方案）。
- 基準：同一換股日、價格資料庫全部股票等權持有到下次換股。另附每筆入選固定持有 20／60 日的超額報酬、大盤狀態分組、穩健性（bootstrap 區間、拿掉最好一年、拿掉最好 1% 交易）。
- 持有期與出場（`exit_study.csv`）：以「前 20＋均量」為選股，比較每月換股、持有 2／3 個月（每月買一批）、緩衝（跌出前 40 才賣）、停損 10%／15%。
- 已知偏誤：股票池為目前仍上市櫃的普通股（存活者偏誤）；股價用 `backtest_103.py fetch --source yahoo` 的快取。
