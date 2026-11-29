# backtest_103.py
"""
我的選股103 回測（規則與 local_screener.coarse_screen + evaluate_103 相同）

用法（在專案資料夾的 cmd）：
    .venv-mcp\\Scripts\\python backtest_103.py fetch     # 抓日線到 .cache/bt103/（需網路；可中斷、重跑會續抓）
    .venv-mcp\\Scripts\\python backtest_103.py run       # 離線回測，結果寫到 mcp_output/backtest_103/

    # 改用 Yahoo Finance（快很多；需先 pip install yfinance）
    .venv-mcp\\Scripts\\python backtest_103.py fetch --source yahoo   # 存到 .cache/bt103/prices_yahoo/
    .venv-mcp\\Scripts\\python backtest_103.py compare                # 比對兩個來源重疊的股票
    .venv-mcp\\Scripts\\python backtest_103.py run --source yahoo

    # 成交量分佈（POC）：每次 run 都會附「POC 比較」（summary.json、poc_compare.csv）
    .venv-mcp\\Scripts\\python backtest_103.py run --source yahoo --poc-lookback 250   # 改看 52 週
    .venv-mcp\\Scripts\\python backtest_103.py run --source yahoo --poc-filter         # 正式交易也加第 9 條件
    .venv-mcp\\Scripts\\python backtest_103.py run --source yahoo --workers 1          # 不平行（預設自動用多核心，結果相同）

    # 大盤濾網：每次 run 都會附「大盤濾網」（summary.json），依訊號日收盤的大盤狀態分組
    .venv-mcp\\Scripts\\python backtest_103.py fetch-index    # 抓加權指數到 .cache/bt103/taiex.csv（需網路；沒抓只用全市場等權指數）

設計：
- 訊號：第 t 天收盤後依 8 個條件選出；第 t+1 天開盤買進。開盤即漲停（≥ 昨收 × 1.095）視為買不到。
- 報酬用還原價（除權息、面額變更、減資）計算；訊號本身用原始價（和實際選股時看到的一致）。
- 交易成本：來回 0.585%（手續費 0.1425% × 2 ＋ 證交稅 0.3%）。
- 基準：同一買進日、全部股票等權重的同樣持有期報酬。
- 已知偏誤：股票池是「目前仍上市櫃」的普通股（已下市股票不在內，存活者偏誤）；
  紅K棒幅的昨收用前一交易日收盤，除權息當天與證交所的參考價略有不同。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import asdict
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
CACHE = ROOT / ".cache" / "bt103"
PRICES = CACHE / "prices"
PRICES_YAHOO = CACHE / "prices_yahoo"
DIVS = CACHE / "dividends"
OUT = ROOT / "mcp_output" / "backtest_103"
COST = 0.00585
LIMIT_UP_OPEN = 1.095
_COMMON = re.compile(r"^[1-9]\d{3}$")


def _load_token() -> None:
    if os.getenv("FINMIND_API_TOKEN"):
        return
    p = ROOT / ".streamlit" / "secrets.toml"
    if p.exists():
        m = re.search(r'^\s*FINMIND_API_TOKEN\s*=\s*["\']([^"\']+)["\']', p.read_text(encoding="utf-8"), re.M)
        if m:
            os.environ["FINMIND_API_TOKEN"] = m.group(1)


# ──────────────────────────────────────────────────────────────────────────────
# 訊號（純計算，不連網）
# ──────────────────────────────────────────────────────────────────────────────
def _kd_arrays(high, low, close, n=9, init=50.0):
    from indicators import tw_kd
    k, d = tw_kd(pd.Series(high), pd.Series(low), pd.Series(close), n, init)
    return k.to_numpy(), d.to_numpy()


def weekly_k_asof(df: pd.DataFrame, n: int = 9, init: float = 50.0) -> tuple[np.ndarray, np.ndarray]:
    """
    每個交易日「當下」的週 K 與上一週 K，等同 evaluate_103 把日線截到當天後算 to_weekly + tw_kd：
    本週未收完也算一根（週一到當天的高低收），前幾週為完整週線。
    """
    idx = df.index
    wk = idx.to_period("W-FRI")
    g = pd.DataFrame({"high": df["high"].to_numpy(), "low": df["low"].to_numpy(),
                      "close": df["close"].to_numpy(), "w": wk})
    W = g.groupby("w", sort=True).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    Kw, _ = _kd_arrays(W["high"].to_numpy(), W["low"].to_numpy(), W["close"].to_numpy(), n, init)
    wpos = pd.Index(W.index).get_indexer(wk)                       # 每天所在的週序號
    wtd_high = g.groupby("w")["high"].cummax().to_numpy()
    wtd_low = g.groupby("w")["low"].cummin().to_numpy()
    Wh, Wl = W["high"].to_numpy(), W["low"].to_numpy()
    # 前 n-1 個完整週的最高／最低（不含本週）
    prev_hh = pd.Series(Wh).rolling(n - 1, min_periods=n - 1).max().shift(1).to_numpy()
    prev_ll = pd.Series(Wl).rolling(n - 1, min_periods=n - 1).min().shift(1).to_numpy()
    c = g["close"].to_numpy()
    k_now = np.full(len(c), np.nan)
    k_prev = np.full(len(c), np.nan)
    for i in range(len(c)):
        j = wpos[i]
        if j < n - 1:
            continue
        hh = max(prev_hh[j], wtd_high[i])
        ll = min(prev_ll[j], wtd_low[i])
        rsv = 50.0 if hh == ll else (c[i] - ll) / (hh - ll) * 100
        pk = init if j == n - 1 else Kw[j - 1]
        k_now[i] = pk * 2 / 3 + rsv / 3
        k_prev[i] = Kw[j - 1] if j >= 1 else np.nan
    return k_now, k_prev


def conditions_103(df: pd.DataFrame, p) -> pd.DataFrame:
    """df：原始日線 open/high/low/close/volume（股），DatetimeIndex。回傳每天 8 個條件的布林值與指標。"""
    d = df.sort_index()
    c, o, v = d["close"], d["open"], d["volume"]
    prev_c, prev_v = c.shift(1), v.shift(1)
    ma20, ma60 = c.rolling(20).mean(), c.rolling(60).mean()
    dk, dd = _kd_arrays(d["high"].to_numpy(), d["low"].to_numpy(), c.to_numpy(), p.kd_period)
    wk, wk_prev = weekly_k_asof(d, p.kd_period)
    denom = o if p.red_k_base == "open" else prev_c
    red_k = (c - o) / denom * 100
    lots = v / 1000
    out = pd.DataFrame(index=d.index)
    out["red_k"], out["vol_lots"] = red_k, lots
    out["ma60_dev"] = (c / ma60 - 1) * 100
    out["day_k"], out["day_d"], out["week_k"], out["week_k_prev"] = dk, dd, wk, wk_prev
    out["c1_red_k"] = red_k.between(p.red_k_min, p.red_k_max)
    out["c2_volume"] = lots.between(p.vol_min, p.vol_max)
    out["c3_ma60_dev"] = out["ma60_dev"].between(p.ma60_dev_min, p.ma60_dev_max)
    out["c4_week_k"] = out["week_k"].between(p.wk_min, p.wk_max)
    out["c5_week_k_up"] = (out["week_k"] > out["week_k_prev"]) if p.require_wk_up else True
    out["c6_ma20_lt_ma60"] = (ma20 < ma60) if p.require_ma20_lt_ma60 else True
    out["c7_dk_gt_dd"] = (out["day_k"] > out["day_d"]) if p.require_dk_gt_dd else True
    out["c8_vol_up"] = v > p.vol_ratio * prev_v
    # 9.（選用）成交量分佈：與 evaluate_103 相同（回看含當天 poc_lookback 根、對數價格格）
    from indicators import poc_condition, rolling_volume_profile
    N = getattr(p, "poc_lookback", 125)
    poc, val, vah = rolling_volume_profile(d["high"], d["low"], v, N,
                                           getattr(p, "poc_bin_pct", 1.0), getattr(p, "poc_va_pct", 70.0))
    out["poc"], out["val"], out["vah"] = poc, val, vah
    out["poc_dist"] = (c / out["poc"] - 1) * 100
    lo_n = d["low"].rolling(N, min_periods=1).min()
    hi_n = d["high"].rolling(N, min_periods=1).max()
    out["poc_pos"] = (out["poc"] - lo_n) / (hi_n - lo_n)                 # POC 在回看區間的位置：0＝最低、1＝最高
    out["c9_poc"] = poc_condition(c.to_numpy(), poc, vah, getattr(p, "poc_tol", 3.0),
                                  getattr(p, "poc_allow_above", True))
    enough = pd.Series(np.arange(len(d)) >= 60, index=d.index)          # 和 evaluate_103 一樣至少 61 根
    cond = COND_KEYS + ["c9_poc"]
    out[cond] = out[cond].fillna(False).astype(bool) & enough.to_numpy()[:, None]
    keys = COND_KEYS + (["c9_poc"] if getattr(p, "poc_filter", False) else [])
    out["signal"] = out[keys].all(axis=1)
    return out


COND_KEYS = ["c1_red_k", "c2_volume", "c3_ma60_dev", "c4_week_k", "c5_week_k_up",
             "c6_ma20_lt_ma60", "c7_dk_gt_dd", "c8_vol_up"]
COND_LABEL = {"c1_red_k": "1 紅K棒幅", "c2_volume": "2 成交張數", "c3_ma60_dev": "3 季線乖離",
              "c4_week_k": "4 週K上限", "c5_week_k_up": "5 週K向上", "c6_ma20_lt_ma60": "6 MA20<MA60",
              "c7_dk_gt_dd": "7 日K>日D", "c8_vol_up": "8 量增"}


# ──────────────────────────────────────────────────────────────────────────────
# 資料
# ──────────────────────────────────────────────────────────────────────────────
def universe_markets() -> dict[str, str]:
    """{代碼: 上市／上櫃}（目前仍掛牌的普通股）。"""
    import twstock
    return {c: i.market for c, i in sorted(twstock.codes.items())
            if _COMMON.match(c) and i.type == "股票" and i.market in ("上市", "上櫃")}


def universe() -> list[str]:
    return sorted(universe_markets())


def load_prices(code: str, folder: Path | None = None) -> pd.DataFrame | None:
    f = (folder or PRICES) / f"{code}.csv.gz"
    if not f.exists() or f.stat().st_size < 60:
        return None
    df = pd.read_csv(f, parse_dates=["date"]).set_index("date").sort_index()
    df = df[(df["close"] > 0) & (df["open"] > 0) & (df["high"] > 0)]
    return df if len(df) else None


def _fetch_retry(dataset: str, code: str | None, start, end=None, label=""):
    import finmind_client as fc
    while True:
        try:
            return fc.fetch(dataset, code, start, end)
        except fc.FinMindError as e:
            if e.kind == "rate_limit":
                print(f"  FinMind 額度用完，{fc.QUOTA_COOLDOWN // 60} 分鐘後自動續抓…（{label}）", flush=True)
                time.sleep(fc.QUOTA_COOLDOWN)
                fc.reset_quota_block()
                continue
            raise


def fetch_all(start: str, refresh_days: int = 5) -> None:
    _load_token()
    PRICES.mkdir(parents=True, exist_ok=True)
    DIVS.mkdir(parents=True, exist_ok=True)
    codes = universe()
    today = date.today()
    todo = []
    for c in codes:
        f = PRICES / f"{c}.csv.gz"
        if not f.exists():
            todo.append(c)
        elif f.stat().st_size >= 60:
            last = pd.read_csv(f, usecols=["date"])["date"].max()
            if pd.Timestamp(last).date() < today - timedelta(days=refresh_days):
                todo.append(c)
    print(f"[1/3] 日線：股票池 {len(codes)} 檔，需抓 {len(todo)} 檔（已快取 {len(codes) - len(todo)} 檔）", flush=True)
    t0 = time.time()
    for i, c in enumerate(todo, 1):
        try:
            df = _fetch_retry("TaiwanStockPrice", c, start, today, c)
        except Exception as e:                       # noqa: BLE001
            print(f"  {c} 失敗：{e}", flush=True)
            continue
        if df.empty:
            (PRICES / f"{c}.csv.gz").write_bytes(b"")                    # 標記：沒有資料
        else:
            out = df.rename(columns={"max": "high", "min": "low", "Trading_Volume": "volume"})[
                ["date", "open", "high", "low", "close", "volume"]]
            out.to_csv(PRICES / f"{c}.csv.gz", index=False)
        if i % 50 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"  {i}/{len(todo)}，已花 {el / 60:.0f} 分鐘", flush=True)

    print("[2/3] 面額變更／分割、減資（全市場各 1 次）", flush=True)
    for ds, fn in (("TaiwanStockSplitPrice", "split.csv"),
                   ("TaiwanStockCapitalReductionReferencePrice", "reduction.csv")):
        try:
            _fetch_retry(ds, None, start, today, ds).to_csv(CACHE / fn, index=False)
        except Exception as e:                       # noqa: BLE001
            print(f"  {ds} 失敗（報酬不還原此類事件）：{e}", flush=True)

    from local_screener import Screen103Params
    p = Screen103Params()
    sig_codes = []
    for c in codes:
        df = load_prices(c)
        if df is not None and len(df) > 61 and conditions_103(df, p)["signal"].any():
            sig_codes.append(c)
    todo = [c for c in sig_codes if not (DIVS / f"{c}.csv").exists()]
    print(f"[3/3] 除權息：有訊號的 {len(sig_codes)} 檔，需抓 {len(todo)} 檔", flush=True)
    for i, c in enumerate(todo, 1):
        try:
            _fetch_retry("TaiwanStockDividendResult", c, start, today, c).to_csv(DIVS / f"{c}.csv", index=False)
        except Exception as e:                       # noqa: BLE001
            print(f"  {c} 除權息失敗：{e}", flush=True)
        if i % 50 == 0 or i == len(todo):
            print(f"  {i}/{len(todo)}", flush=True)
    print("完成。接著執行：python backtest_103.py run", flush=True)


# ──────────────────────────────────────────────────────────────────────────────
# Yahoo Finance（yfinance）
#   Close／Open／High／Low：已做分割調整、未做除息調整；Adj Close：分割＋除息都調整。
#   代碼：上市 2330.TW、上櫃 6488.TWO。
# ──────────────────────────────────────────────────────────────────────────────
YAHOO_CHUNK = 80


def _yahoo_frame(raw: pd.DataFrame, ticker: str) -> pd.DataFrame | None:
    """yf.download(group_by='ticker') 的結果 → 單一股票的小寫欄位表。"""
    if isinstance(raw.columns, pd.MultiIndex):
        if ticker not in raw.columns.get_level_values(0):
            return None
        df = raw[ticker]
    else:
        df = raw
    cols = {"Open": "open", "High": "high", "Low": "low", "Close": "close",
            "Adj Close": "adj_close", "Volume": "volume"}
    if not set(cols) <= set(df.columns):
        return None
    out = df[list(cols)].rename(columns=cols).dropna(subset=["close"])
    out = out[(out["close"] > 0) & (out["volume"] > 0)]
    if out.empty:
        return None
    out.index = pd.to_datetime(out.index).tz_localize(None).normalize()
    out.index.name = "date"
    return out


def fetch_yahoo(start: str) -> None:
    try:
        import yfinance as yf
    except ImportError:
        sys.exit("沒有安裝 yfinance：請先執行  .venv-mcp\\Scripts\\pip install yfinance")
    PRICES_YAHOO.mkdir(parents=True, exist_ok=True)
    mk = universe_markets()
    todo = [c for c in mk if not (PRICES_YAHOO / f"{c}.csv.gz").exists()]
    print(f"[Yahoo] 股票池 {len(mk)} 檔，需抓 {len(todo)} 檔（每批 {YAHOO_CHUNK} 檔）", flush=True)
    t0, missing = time.time(), []
    for i in range(0, len(todo), YAHOO_CHUNK):
        batch = todo[i:i + YAHOO_CHUNK]
        tickers = {f"{c}.{'TW' if mk[c] == '上市' else 'TWO'}": c for c in batch}
        raw = None
        for attempt in range(3):
            try:
                raw = yf.download(list(tickers), start=start, auto_adjust=False, actions=False,
                                  group_by="ticker", threads=True, progress=False)
                break
            except Exception as e:                       # noqa: BLE001
                wait = 30 * (attempt + 1)
                print(f"  第 {i // YAHOO_CHUNK + 1} 批失敗（{e}），{wait} 秒後重試", flush=True)
                time.sleep(wait)
        if raw is None:
            print("  連續失敗，先停止；稍後重跑會從這裡續抓。", flush=True)
            return
        for t, c in tickers.items():
            df = _yahoo_frame(raw, t)
            if df is None:
                missing.append(c)
                (PRICES_YAHOO / f"{c}.csv.gz").write_bytes(b"")            # 標記：Yahoo 沒有資料
            else:
                df.reset_index().to_csv(PRICES_YAHOO / f"{c}.csv.gz", index=False)
        print(f"  {min(i + YAHOO_CHUNK, len(todo))}/{len(todo)}，已花 {(time.time() - t0) / 60:.1f} 分鐘", flush=True)
        time.sleep(2)
    print(f"完成。Yahoo 沒有資料：{len(missing)} 檔{('（例：' + '、'.join(missing[:10]) + '）') if missing else ''}")
    print("接著執行：python backtest_103.py compare（比對 FinMind 與 Yahoo）", flush=True)


def adjusted_yahoo(df: pd.DataFrame) -> pd.DataFrame:
    """Yahoo：用 Adj Close ÷ Close 的比值把開高低收一起做除息還原（分割已含在原始價裡）。"""
    f = (df["adj_close"] / df["close"]).astype(float)
    return pd.DataFrame({k: df[k].astype(float) * f for k in ("open", "high", "low", "close")}, index=df.index)


def compare_sources(tol: float = 0.005) -> pd.DataFrame:
    """比對 FinMind 與 Yahoo 重疊股票：逐日收盤價、成交量差異，以及「成交張數 ≥ 5000」判斷是否一致。"""
    rows = []
    for f in sorted(PRICES.glob("*.csv.gz")):
        code = f.name[:4]
        a, b = load_prices(code), load_prices(code, PRICES_YAHOO)
        if a is None or b is None:
            continue
        j = a.join(b, how="inner", lsuffix="_fm", rsuffix="_yh")
        if len(j) < 20:
            continue
        cdiff = (j["close_yh"] / j["close_fm"] - 1).abs()
        vr = j["volume_yh"] / j["volume_fm"]
        lots_fm, lots_yh = j["volume_fm"] / 1000 >= 5000, j["volume_yh"] / 1000 >= 5000
        rows.append({
            "代碼": code, "FinMind天數": len(a), "Yahoo天數": len(b), "重疊天數": len(j),
            "Yahoo缺的天數": int(len(a.index.difference(b.index))),
            "收盤差>0.5%的天數比例(%)": round(float((cdiff > tol).mean() * 100), 2),
            "成交量比(中位數)": round(float(vr.median()), 3),
            "成交量差>5%的天數比例(%)": round(float(((vr - 1).abs() > 0.05).mean() * 100), 2),
            "張數≥5000判斷不一致天數": int((lots_fm != lots_yh).sum()),
        })
    return pd.DataFrame(rows)


def _events_for(code: str, split: pd.DataFrame, red: pd.DataFrame) -> pd.DataFrame:
    rows = []
    f = DIVS / f"{code}.csv"
    if f.exists() and f.stat().st_size > 10:
        dv = pd.read_csv(f)
        for d, b, a in zip(dv["date"], dv["before_price"], dv["after_price"]):
            if b > 0 and a > 0:
                rows.append((pd.Timestamp(d), a / b))
    for src, bcol, acol in ((split, "before_price", "after_price"),
                            (red, "ClosingPriceonTheLastTradingDay", "PostReductionReferencePrice")):
        if src is None or src.empty or bcol not in src.columns:
            continue
        s = src[src["stock_id"].astype(str) == code]
        for d, b, a in zip(s["date"], s[bcol], s[acol]):
            if b > 0 and a > 0:
                rows.append((pd.Timestamp(d), a / b))
    return pd.DataFrame(rows, columns=["date", "factor"])


def adjusted(df: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """open/high/low/close 向後還原（事件日之前 × factor）。"""
    out = df[["open", "high", "low", "close"]].astype(float).copy()
    if events is not None and len(events):
        for d, f in events.groupby("date")["factor"].prod().items():
            out.loc[out.index < d] *= f
    return out


# ──────────────────────────────────────────────────────────────────────────────
# 交易模擬
# ──────────────────────────────────────────────────────────────────────────────
HOLDS = (1, 3, 5, 10, 20, 60)
RULES = [  # (名稱, 停損%, 停利%, 最長持有天數)
    ("持有5日", None, None, 5), ("持有10日", None, None, 10), ("持有20日", None, None, 20),
    ("停損5%＋持有10日", 5, None, 10), ("停損8%＋持有20日", 8, None, 20), ("停損10%＋持有20日", 10, None, 20),
    ("停損8%＋停利15%＋持有20日", 8, 15, 20), ("停損5%＋停利10%＋持有10日", 5, 10, 10),
    ("停損8%＋停利20%＋持有60日", 8, 20, 60),
]


def simulate_rule(adj: pd.DataFrame, e: int, stop, tp, hold: int):
    """e：進場列（隔日開盤買）。回傳 (淨報酬, 出場列, 出場原因)；資料不足回傳 None。"""
    o, h, l, c = (adj[k].to_numpy() for k in ("open", "high", "low", "close"))
    entry = o[e]
    last = e + hold - 1
    if last >= len(c):
        return None
    sp = entry * (1 - stop / 100) if stop else None
    tpp = entry * (1 + tp / 100) if tp else None
    for i in range(e, last + 1):
        if sp is not None and l[i] <= sp:                       # 同一天同時碰到停損與停利 → 保守算停損
            px = min(o[i], sp) if i > e else sp
            return px / entry - 1 - COST, i, "停損"
        if tpp is not None and h[i] >= tpp:
            px = max(o[i], tpp) if i > e else tpp
            return px / entry - 1 - COST, i, "停利"
    return c[last] / entry - 1 - COST, last, "到期"


PORT_RULES = (("持有10日", None, 10), ("停損8%＋持有20日", 8, 20))   # 投組模擬用的出場方式（名稱, 停損%, 天數）


def trade_path(o: np.ndarray, c: np.ndarray, e: int, x: int, exit_px: float | None = None) -> np.ndarray:
    """
    一筆交易從進場日 e（開盤買）到出場日 x（含）的每日報酬：第一天 收盤/開盤、之後 收盤/前一日收盤；
    exit_px＝出場價（停損停利），None＝出場日收盤。來回成本在進場日扣除。
    """
    px = c[e:x + 1].astype(float).copy()
    if exit_px is not None:
        px[-1] = exit_px
    prev = np.r_[o[e], px[:-1]]
    r = px / prev - 1
    r[0] -= COST
    return r


def _stats(r: np.ndarray) -> dict:
    r = r[~np.isnan(r)]
    if len(r) == 0:
        return {"筆數": 0}
    win, loss = r[r > 0], r[r <= 0]
    pf = win.sum() / -loss.sum() if loss.sum() < 0 else None
    return {"筆數": int(len(r)), "勝率(%)": round(float((r > 0).mean() * 100), 1),
            "平均(%)": round(float(r.mean() * 100), 2), "中位數(%)": round(float(np.median(r) * 100), 2),
            "平均獲利(%)": round(float(win.mean() * 100), 2) if len(win) else None,
            "平均虧損(%)": round(float(loss.mean() * 100), 2) if len(loss) else None,
            "獲利因子": round(float(pf), 2) if pf else None,
            "最差(%)": round(float(r.min() * 100), 2), "最佳(%)": round(float(r.max() * 100), 2)}


YAHOO_JUMP = 0.105      # 台股漲跌幅 10%：還原後單日漲跌超過這個值，視為 Yahoo 分割／除權資料錯誤
TAINT_DAYS = 60         # 疑似錯誤日前後 60 個交易日內的訊號、基準報酬都剔除


def yahoo_taint(adj_close: pd.Series, skip_first: int = 5, days: int = TAINT_DAYS) -> np.ndarray:
    """回傳布林陣列：True＝該日前後 days 日內有不合理跳動（上市前 skip_first 日無漲跌幅限制，不算）。"""
    r = adj_close.astype(float).pct_change().abs().to_numpy()
    bad = np.zeros(len(r), bool)
    bad[skip_first:] = r[skip_first:] > YAHOO_JUMP
    out = np.zeros(len(r), bool)
    for i in np.nonzero(bad)[0]:
        out[max(0, i - days): i + days + 1] = True
    return out


POC_CORE = ["c4_week_k", "c5_week_k_up", "c7_dk_gt_dd", "c8_vol_up"]   # 103 核心：週K低檔向上、日K>日D、量增


def poc_versions(cond: pd.DataFrame) -> dict[str, np.ndarray]:
    """POC 比較用的各版本訊號（每個元素：該日收盤後是否出訊號）。"""
    g = lambda k: cond[k].to_numpy(bool)
    all8 = np.logical_and.reduce([g(k) for k in COND_KEYS])
    core = np.logical_and.reduce([g(k) for k in POC_CORE])
    c9 = g("c9_poc")
    low = (cond["poc_pos"].to_numpy() <= 1 / 3)
    return {
        "103 原始 8 條件": all8,
        "103 + POC": all8 & c9,
        "103 核心（無 POC）": core,
        "POC + 103 核心": core & c9,
        "POC + 103 核心 + POC在低檔": core & c9 & low,
        "POC 單獨": c9,
    }


def _process_stock(code: str, folder: Path, source: str, p, t_start, t_end, split, red):
    """
    單一股票的回測（訊號、基準報酬、POC 版本、條件拆解、正式交易）。只依賴傳入的參數，
    所以可以丟給其他行程執行；回傳的各項由 run() 依股票代碼順序彙總，結果與逐檔依序跑完全相同。
    資料不足時回傳 None。
    """
    raw = load_prices(code, folder)
    if raw is None or len(raw) < 130:
        return None
    trades, bench_parts, ablation_rows = [], [], []
    paths: dict[str, list] = {name: [] for name, *_ in PORT_RULES}
    poc_rows: dict[str, list] = {}
    n_skip_limit = n_taint = n_taint_stock = 0
    cond = conditions_103(raw, p)
    adj = adjusted_yahoo(raw) if source == "yahoo" else adjusted(raw, _events_for(code, split, red))
    taint = yahoo_taint(raw["adj_close"]) if source == "yahoo" else np.zeros(len(raw), bool)
    n_taint_stock += int(taint.any())
    ao, ac = adj["open"].to_numpy(), adj["close"].to_numpy()
    rc, ro = raw["close"].to_numpy(), raw["open"].to_numpy()
    dates = raw.index
    # 基準：每天收盤後「買全部」→ 隔日開盤進場、持有 N 日（等權重平均在後面按日期彙總）
    b = {}
    for H in (5, 10, 20, 60):
        fwd = np.full(len(ac), np.nan)                        # 索引＝訊號日 t；進場 t+1 開盤、出場 t+H 收盤
        ent = np.arange(1, len(ac))
        ex = ent + H - 1
        ok = ex < len(ac)
        fwd[ent[ok] - 1] = ac[ex[ok]] / ao[ent[ok]] - 1 - COST
        fwd[taint] = np.nan
        b[H] = fwd
    d1 = np.full(len(ac), np.nan)                             # 還原收盤日報酬（全市場等權指數用）
    d1[1:] = ac[1:] / ac[:-1] - 1
    d1[taint] = np.nan
    bench_parts.append(pd.DataFrame({**{f"b{H}": b[H] for H in b}, "d1": d1}, index=dates))
    # POC 比較：各版本訊號 → 隔日開盤進場、持有 5／10／20 日（含成本；開盤漲停、疑似錯誤資料剔除）
    in_rng = (dates >= t_start) & (dates <= t_end)
    tradable = np.zeros(len(dates), bool)
    tradable[:-1] = ro[1:] < rc[:-1] * LIMIT_UP_OPEN
    base_ok = in_rng & tradable & ~taint
    for name, m in poc_versions(cond).items():
        ix = np.flatnonzero(m & base_ok)
        if len(ix):
            poc_rows.setdefault(name, []).append(pd.DataFrame(
                {"代碼": code, "訊號日": dates[ix], "r5": b[5][ix], "r10": b[10][ix], "r20": b[20][ix]}))
    # 條件拆解：拿掉某一條件時的訊號
    cm = cond[COND_KEYS].to_numpy()
    for drop in [None] + COND_KEYS:
        mask = np.ones(len(cond), bool)
        for j, k in enumerate(COND_KEYS):
            if k != drop:
                mask &= cm[:, j]
        for t in np.nonzero(mask & ~taint)[0]:
            if not (t_start <= dates[t] <= t_end) or t + 1 >= len(dates):
                continue
            if ro[t + 1] >= rc[t] * LIMIT_UP_OPEN:
                continue
            r10 = ac[t + 10] / ao[t + 1] - 1 - COST if t + 10 < len(ac) else np.nan
            r20 = ac[t + 20] / ao[t + 1] - 1 - COST if t + 20 < len(ac) else np.nan
            ablation_rows.append((drop or "原始 8 條件", code, dates[t], r10, r20))
    # 正式交易
    for t in np.nonzero(cond["signal"].to_numpy())[0]:
        if not (t_start <= dates[t] <= t_end) or t + 1 >= len(dates):
            continue
        if taint[t]:
            n_taint += 1
            continue
        if ro[t + 1] >= rc[t] * LIMIT_UP_OPEN:
            n_skip_limit += 1
            continue
        e = t + 1
        rec = {"代碼": code, "訊號日": dates[t].date(), "進場日": dates[e].date(), "進場價(原始)": ro[e]}
        for H in HOLDS:
            x = e + H - 1
            rec[f"持有{H}日(%)"] = (ac[x] / ao[e] - 1 - COST) * 100 if x < len(ac) else np.nan
        w = slice(e, min(e + 20, len(ac)))
        rec["20日內最大浮虧(%)"] = (adj["low"].to_numpy()[w].min() / ao[e] - 1) * 100
        rec["20日內最大浮盈(%)"] = (adj["high"].to_numpy()[w].max() / ao[e] - 1) * 100
        for name, s, tp, hold in RULES:
            res = simulate_rule(adj, e, s, tp, hold)
            rec[name] = res[0] * 100 if res else np.nan
            rec[name + "_出場"] = res[2] if res else None
            rec[name + "_天數"] = (res[1] - e + 1) if res else None
        for k in ("red_k", "vol_lots", "ma60_dev", "day_k", "day_d", "week_k"):
            rec[k] = cond[k].iloc[t]
        trades.append(rec)
        for name, stop, hold in PORT_RULES:                       # 投組模擬：每日報酬路徑（與 trades 同順序）
            res = simulate_rule(adj, e, stop, None, hold)
            if res is None:
                paths[name].append(None)
                continue
            exit_px = (res[0] + COST + 1) * ao[e]
            paths[name].append((dates[e:res[1] + 1].to_numpy(), trade_path(ao, ac, e, res[1], exit_px)))
    return trades, bench_parts, ablation_rows, poc_rows, n_skip_limit, n_taint, n_taint_stock, paths


def _auto_workers() -> int:
    """預設行程數：留一顆核心給系統，最多 8 個。"""
    return max(1, min((os.cpu_count() or 2) - 1, 8))


def _map_stocks(fn, items: list, workers: int):
    """依序回傳 fn(item)。workers > 1 時用多行程（順序仍與 items 相同）。"""
    if workers <= 1 or len(items) <= 1:
        yield from map(fn, items)
        return
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    # 一律用 spawn（Windows 的預設）：各平台行為一致，也避開多執行緒程式 fork 可能卡死的問題
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as ex:
        yield from ex.map(fn, items, chunksize=max(1, min(16, len(items) // (workers * 4))))


def run(start: str, end: str | None = None, source: str = "finmind",
        codes: set[str] | None = None, tag: str = "", p=None, workers: int = 1) -> dict:
    from local_screener import Screen103Params
    p = p or Screen103Params()
    folder = PRICES_YAHOO if source == "yahoo" else PRICES
    out_dir = OUT / (source + tag)
    out_dir.mkdir(parents=True, exist_ok=True)
    split = pd.read_csv(CACHE / "split.csv") if (CACHE / "split.csv").exists() else None
    red = pd.read_csv(CACHE / "reduction.csv") if (CACHE / "reduction.csv").exists() else None
    t_start, t_end = pd.Timestamp(start), pd.Timestamp(end) if end else pd.Timestamp.max

    trades, bench_parts, ablation_rows = [], [], []
    paths: dict[str, list] = {name: [] for name, *_ in PORT_RULES}
    poc_rows: dict[str, list] = {}
    n_stock = n_skip_limit = n_taint = n_taint_stock = 0
    todo = [f.name[:4] for f in sorted(folder.glob("*.csv.gz")) if codes is None or f.name[:4] in codes]
    work = partial(_process_stock, folder=folder, source=source, p=p, t_start=t_start, t_end=t_end,
                   split=split, red=red)
    for res in _map_stocks(work, todo, workers):
        if res is None:
            continue
        n_stock += 1
        tr, bp, ab, pr, n_lim, n_tnt, n_tnt_stock, pa = res
        trades += tr
        for name in paths:
            paths[name] += pa[name]
        bench_parts += bp
        ablation_rows += ab
        for name, parts in pr.items():
            poc_rows.setdefault(name, []).extend(parts)
        n_skip_limit += n_lim
        n_taint += n_tnt
        n_taint_stock += n_tnt_stock

    T = pd.DataFrame(trades)
    B_all = pd.concat(bench_parts).groupby(level=0).mean()           # 每個訊號日：全市場等權重
    B = B_all[(B_all.index >= t_start) & (B_all.index <= t_end)]
    regime_frames = market_regimes(B_all)
    if not T.empty:
        T = add_regime_columns(T, regime_frames)
    T.to_csv(out_dir / "trades.csv", index=False, encoding="utf-8-sig")
    B.drop(columns="d1").to_csv(out_dir / "bench.csv", index_label="date")
    pd.DataFrame({name: R["close"] for name, R in regime_frames.items()}).to_csv(
        out_dir / "market_index.csv", index_label="date")
    summary = {"資料來源": source, "期間": [start, end or str(B.index.max().date())], "股票池": n_stock,
               "訊號數": int(len(T) + n_skip_limit + n_taint), "開盤漲停買不到": n_skip_limit,
               "資料疑似錯誤剔除": n_taint, "有疑似錯誤的股票數": n_taint_stock, "可交易筆數": int(len(T)),
               "成本": "來回 0.585%", "params": asdict(p)}
    if T.empty:
        with open(out_dir / "summary.json", "w", encoding="utf-8") as fh:
            json.dump(summary, fh, ensure_ascii=False, indent=1)
        return summary
    T["訊號日"] = pd.to_datetime(T["訊號日"])
    bmap = B.reindex(T["訊號日"])
    hold_tbl = {}
    for H in HOLDS:
        r = T[f"持有{H}日(%)"].to_numpy() / 100
        row = _stats(r)
        if f"b{H}" in B.columns:
            bm = bmap[f"b{H}"].to_numpy()
            ok = ~np.isnan(r) & ~np.isnan(bm)
            row["同日全市場平均(%)"] = round(float(bm[ok].mean() * 100), 2)
            row["超額報酬平均(%)"] = round(float((r[ok] - bm[ok]).mean() * 100), 2)
            row["贏過全市場比例(%)"] = round(float((r[ok] > bm[ok]).mean() * 100), 1)
        hold_tbl[f"持有{H}日"] = row
    summary["固定持有"] = hold_tbl
    summary["全市場基準(每天買進)"] = {f"持有{H}日": _stats(B[f"b{H}"].to_numpy()) for H in (5, 10, 20, 60)}
    rule_tbl = {}
    for name, *_ in RULES:
        row = _stats(T[name].to_numpy() / 100)
        row["出場原因"] = T[name + "_出場"].value_counts().to_dict()
        row["平均持有天數"] = round(float(T[name + "_天數"].mean()), 1)
        rule_tbl[name] = row
    summary["出場規則"] = rule_tbl
    T["年"] = T["訊號日"].dt.year
    summary["逐年(持有10日)"] = {int(y): _stats(g["持有10日(%)"].to_numpy() / 100) for y, g in T.groupby("年")}
    summary["逐年(停損8%＋持有20日)"] = {int(y): _stats(g["停損8%＋持有20日"].to_numpy() / 100)
                                     for y, g in T.groupby("年")}
    summary["20日內最大浮虧"] = {"平均(%)": round(float(T["20日內最大浮虧(%)"].mean()), 2),
                             "中位數(%)": round(float(T["20日內最大浮虧(%)"].median()), 2),
                             "跌超過8%的比例(%)": round(float((T["20日內最大浮虧(%)"] <= -8).mean() * 100), 1)}
    A = pd.DataFrame(ablation_rows, columns=["版本", "代碼", "訊號日", "r10", "r20"])
    abl = {}
    for ver in ["原始 8 條件"] + COND_KEYS:                       # 原始版本排第一列
        g = A[A["版本"] == ver]
        if g.empty:
            continue
        bm10 = B.reindex(g["訊號日"])["b10"].to_numpy()
        r10 = g["r10"].to_numpy()
        ok = ~np.isnan(r10) & ~np.isnan(bm10)
        label = ver if ver == "原始 8 條件" else "拿掉 " + COND_LABEL[ver]
        abl[label] = {"訊號數": int(len(g)), **{k: v for k, v in _stats(r10).items() if k in ("勝率(%)", "平均(%)", "中位數(%)")},
                      "10日超額平均(%)": round(float((r10[ok] - bm10[ok]).mean() * 100), 2) if ok.any() else None}
    summary["條件拆解(持有10日)"] = abl
    summary["POC 比較"] = poc_compare(poc_rows, B, out_dir)
    # 投組模擬：每筆訊號等權重、同時持有不限檔數；沒有部位的日子報酬 0
    port_ctx = {"paths": paths, "calendar": B_all.index}
    variants = [("全額等權", None), (f"每筆1/{PORT_SLOTS}", PORT_SLOTS)]
    summary["投組模擬"] = {f"{name}｜{vn}": portfolio(T, name, slots=k, **port_ctx)
                       for name, *_ in PORT_RULES for vn, k in variants}
    summary["投組模擬說明"] = PORT_NOTE
    pd.DataFrame({f"{name}｜{vn}": equity_curve(T, name, slots=k, **port_ctx)
                  for name, *_ in PORT_RULES for vn, k in variants}).to_csv(out_dir / "equity.csv", index_label="date")
    summary["大盤濾網"] = {name: regime_compare(T, B, R, port_ctx) for name, R in regime_frames.items()}
    with open(out_dir / "summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1, default=str)
    return summary


POC_TRADES_MAX = 20000      # 訊號數不超過這個的 POC 版本另存逐筆到 poc_trades.csv


def poc_compare(poc_rows: dict, B: pd.DataFrame, out_dir: Path) -> dict:
    """各版本：訊號數、持有 5／10／20 日的勝率與報酬，以及相對同日全市場的超額報酬。"""
    res, flat, keep = {}, [], []
    order = ["103 原始 8 條件", "103 + POC", "103 核心（無 POC）", "POC + 103 核心",
             "POC + 103 核心 + POC在低檔", "POC 單獨"]
    for name in order:
        parts = poc_rows.get(name)
        if not parts:
            res[name] = {"訊號數": 0}
            continue
        g = pd.concat(parts, ignore_index=True)
        row = {"訊號數": int(len(g)), "股票數": int(g["代碼"].nunique())}
        bm = B.reindex(g["訊號日"])
        for H in (5, 10, 20):
            r = g[f"r{H}"].to_numpy(); b = bm[f"b{H}"].to_numpy()
            ok = ~np.isnan(r) & ~np.isnan(b)
            st = _stats(r)
            row[f"{H}日勝率(%)"] = st.get("勝率(%)")
            row[f"{H}日平均(%)"] = st.get("平均(%)")
            row[f"{H}日中位數(%)"] = st.get("中位數(%)")
            row[f"{H}日超額平均(%)"] = round(float((r[ok] - b[ok]).mean() * 100), 2) if ok.any() else None
            row[f"{H}日贏過全市場(%)"] = round(float((r[ok] > b[ok]).mean() * 100), 1) if ok.any() else None
        g["年"] = pd.to_datetime(g["訊號日"]).dt.year
        for H in (10, 20):
            row[f"逐年{H}日超額平均(%)"] = {
                int(y): round(float(np.nanmean(gg[f"r{H}"].to_numpy() - B.reindex(gg["訊號日"])[f"b{H}"].to_numpy()) * 100), 2)
                for y, gg in g.groupby("年")}
        if len(g) <= POC_TRADES_MAX:                                      # 訊號少的版本另存逐筆，供逐年／集中度分析
            keep.append(g.assign(版本=name, b10=bm["b10"].to_numpy(), b20=bm["b20"].to_numpy()))
        res[name] = row
        flat.append({"版本": name, **{k: v for k, v in row.items() if not isinstance(v, dict)}})
    if flat:
        pd.DataFrame(flat).to_csv(out_dir / "poc_compare.csv", index=False, encoding="utf-8-sig")
    if keep:
        pd.concat(keep, ignore_index=True).drop(columns="年").to_csv(
            out_dir / "poc_trades.csv", index=False, encoding="utf-8-sig")
    return res


# ──────────────────────────────────────────────────────────────────────────────
# 大盤濾網
# ──────────────────────────────────────────────────────────────────────────────
EW_INDEX = "全市場等權指數"
TAIEX_INDEX = "加權指數"


def market_regimes(B_all: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """可用的大盤指數 → 每日大盤狀態。加權指數有抓才有（排第一個，作為 trades.csv 的大盤狀態欄位）。"""
    from market_regime import equal_weight_index, load_taiex, regimes
    out = {}
    taiex = load_taiex()
    if taiex is not None and len(taiex) > 60:
        out[TAIEX_INDEX] = regimes(taiex)
    if "d1" in B_all:
        out[EW_INDEX] = regimes(equal_weight_index(B_all["d1"]))
    return out


def _regime_at(R: pd.DataFrame, when: pd.Series | pd.DatetimeIndex) -> pd.DataFrame:
    """訊號日收盤當下的大盤狀態（指數缺那天就沿用前一個交易日）。"""
    return R.reindex(pd.DatetimeIndex(pd.to_datetime(when)), method="ffill")


def add_regime_columns(T: pd.DataFrame, frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """在交易明細加上第一個指數的大盤狀態與各濾網（1＝符合、0＝不符合）。"""
    from market_regime import FILTERS
    if not frames:
        return T
    name, R = next(iter(frames.items()))
    Rt = _regime_at(R, T["訊號日"])
    T = T.copy()
    T["大盤指數"] = name
    T["大盤狀態"] = Rt["state"].to_numpy()
    for label, col in FILTERS:
        T[label] = Rt[col].to_numpy()
    return T


def _subset_stats(g: pd.DataFrame, B: pd.DataFrame, port_ctx: dict | None = None) -> dict:
    """一組交易：持有 10／20 日的勝率、平均、超額，停損8%＋持有20日，等權投組。"""
    row: dict = {"筆數": int(len(g))}
    if g.empty:
        return row
    bm = B.reindex(pd.to_datetime(g["訊號日"]))
    for H in (10, 20):
        r = g[f"持有{H}日(%)"].to_numpy(dtype=float) / 100
        b = bm[f"b{H}"].to_numpy(dtype=float)
        ok = ~np.isnan(r) & ~np.isnan(b)
        st = _stats(r)
        row[f"{H}日勝率(%)"] = st.get("勝率(%)")
        row[f"{H}日平均(%)"] = st.get("平均(%)")
        row[f"{H}日中位數(%)"] = st.get("中位數(%)")
        row[f"{H}日超額平均(%)"] = round(float((r[ok] - b[ok]).mean() * 100), 2) if ok.any() else None
        row[f"{H}日贏過全市場(%)"] = round(float((r[ok] > b[ok]).mean() * 100), 1) if ok.any() else None
    sl = _stats(g["停損8%＋持有20日"].to_numpy(dtype=float) / 100)
    row["停損8%＋持有20日平均(%)"] = sl.get("平均(%)")
    row["停損8%＋持有20日獲利因子"] = sl.get("獲利因子")
    if port_ctx and len(g) >= 20:
        pf = portfolio(g, "持有10日", slots=PORT_SLOTS, **port_ctx)      # 固定部位：不受訊號多寡影響權重
        row["投組年化(%)"] = pf["年化報酬(%)"]
        row["投組最大回撤(%)"] = pf["最大回撤(%)"]
    return row


def regime_compare(T: pd.DataFrame, B: pd.DataFrame, R: pd.DataFrame, port_ctx: dict | None = None) -> dict:
    """
    依訊號日收盤的大盤狀態分組比較：每個濾網的「符合／不符合」，以及多頭／盤整／空頭三態。
    「同狀態全市場」＝回測期間落在該狀態的每一天、全部股票等權買進的 10 日平均報酬。
    """
    from market_regime import FILTERS, STATE_RULE, STATES
    Rt = _regime_at(R, T["訊號日"])
    Rb = _regime_at(R, B.index)
    res = {"全部": _subset_stats(T, B, port_ctx), "濾網": {}, "大盤狀態": {}, "狀態定義": STATE_RULE}
    for label, col in FILTERS:
        v = Rt[col].to_numpy()
        vb = Rb[col].to_numpy()
        res["濾網"][label] = {}
        for key, val in (("符合", 1.0), ("不符合", 0.0)):
            row = _subset_stats(T.loc[v == val], B, port_ctx)
            days = vb == val
            row["天數比例(%)"] = round(float(days.mean() * 100), 1)
            row["同狀態全市場10日平均(%)"] = round(float(np.nanmean(B["b10"].to_numpy()[days]) * 100), 2) if days.any() else None
            res["濾網"][label][key] = row
    st, stb = Rt["state"].to_numpy(), Rb["state"].to_numpy()
    for s in STATES:
        row = _subset_stats(T.loc[st == s], B, port_ctx)
        days = stb == s
        row["天數比例(%)"] = round(float(days.mean() * 100), 1)
        row["同狀態全市場10日平均(%)"] = round(float(np.nanmean(B["b10"].to_numpy()[days]) * 100), 2) if days.any() else None
        res["大盤狀態"][s] = row
    return res


def print_regime(s: dict) -> None:
    for idx, rc in (s.get("大盤濾網") or {}).items():
        cols = ["筆數", "10日勝率(%)", "10日平均(%)", "10日超額平均(%)", "20日超額平均(%)", "投組年化(%)", "投組最大回撤(%)"]
        rows = {"全部": rc["全部"]}
        for label, d in rc["濾網"].items():
            rows[label + "：符合"] = d["符合"]
            rows[label + "：不符合"] = d["不符合"]
        for k, d in rc["大盤狀態"].items():
            rows["狀態 " + k] = d
        tbl = pd.DataFrame({k: {c: v.get(c) for c in cols} for k, v in rows.items()}).T
        print(f"\n大盤濾網（{idx}；依訊號日收盤的大盤狀態分組）：")
        print(tbl.to_string())


PORT_SLOTS = 20             # 固定部位：每筆用 1/20 資金；同時超過 20 檔時平均分
PORT_NOTE = (f"用每筆交易實際的每日還原價報酬計算、每日再平衡。全額等權＝資金每天平均分給當天所有部位（訊號少時集中在少數幾檔）；"
             f"每筆 1/{PORT_SLOTS}＝每筆部位固定 1/{PORT_SLOTS} 資金、其餘現金（報酬 0），同時超過 {PORT_SLOTS} 檔時平均分。")


def _daily_port(T: pd.DataFrame, rule: str, paths: dict, calendar: pd.DatetimeIndex,
                slots: int | None) -> tuple[pd.Series, pd.Series] | None:
    """每日投組報酬與持股數。slots=None：全額等權；slots=K：每筆 1/K 資金（超過 K 檔時 1/N）。"""
    segs = [paths[rule][i] for i in T.index if i < len(paths[rule]) and paths[rule][i] is not None]
    if not segs:
        return None
    d = pd.DatetimeIndex(np.concatenate([s_[0] for s_ in segs]))
    r = np.concatenate([s_[1] for s_ in segs])
    daily = pd.DataFrame({"r": r}, index=d).groupby(level=0)["r"].agg(["sum", "size"])
    cal = calendar[(calendar >= daily.index.min()) & (calendar <= daily.index.max())].union(daily.index)
    n = daily["size"]
    denom = n if slots is None else np.maximum(n, slots)
    port = (daily["sum"] / denom).reindex(cal).fillna(0.0)
    return port, n.reindex(cal).fillna(0)


def portfolio(T: pd.DataFrame, rule: str, paths: dict, calendar: pd.DatetimeIndex,
              slots: int | None = None) -> dict:
    """
    投組模擬。paths[rule][i]＝第 i 筆交易（T 的 index）的 (日期陣列, 每日報酬陣列)；
    calendar＝交易日曆（沒有部位的交易日報酬 0）；slots 見 _daily_port。
    """
    res = _daily_port(T, rule, paths, calendar, slots)
    if res is None:
        return {"年化報酬(%)": None, "最大回撤(%)": None, "有持股的天數比例(%)": None, "平均同時持股數": None}
    port, count = res
    cal = port.index
    eq = (1 + port).cumprod()
    yrs = len(cal) / 252
    mdd = float((eq / eq.cummax() - 1).min())
    return {"年化報酬(%)": round(float(eq.iloc[-1] ** (1 / yrs) - 1) * 100, 1) if yrs > 0 else None,
            "最大回撤(%)": round(mdd * 100, 1), "有持股的天數比例(%)": round(float((count > 0).mean() * 100), 1),
            "平均同時持股數": round(float(count[count > 0].mean()), 1)}


def equity_curve(T: pd.DataFrame, rule: str, paths: dict, calendar: pd.DatetimeIndex,
                 slots: int | None = None) -> pd.Series:
    """同 portfolio() 的投組淨值（起點 1），給畫圖用。"""
    res = _daily_port(T, rule, paths, calendar, slots)
    return pd.Series(dtype=float) if res is None else (1 + res[0]).cumprod()


def main():
    ap = argparse.ArgumentParser(description="我的選股103 回測")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="抓日線（需網路）")
    f.add_argument("--start", default="2018-06-01")
    f.add_argument("--source", choices=["finmind", "yahoo"], default="finmind")
    sub.add_parser("compare", help="比對 FinMind 與 Yahoo 重疊股票的資料差異（離線）")
    fi = sub.add_parser("fetch-index", help="抓加權指數日線到 .cache/bt103/taiex.csv（需網路，大盤濾網用）")
    fi.add_argument("--start", default="2017-06-01")
    r = sub.add_parser("run", help="離線回測")
    r.add_argument("--start", default="2019-01-01")
    r.add_argument("--end", default=None)
    r.add_argument("--source", choices=["finmind", "yahoo"], default="finmind")
    r.add_argument("--overlap", action="store_true", help="只跑 FinMind 也有抓到的股票（用來比對兩個來源的回測結果）")
    r.add_argument("--poc-filter", action="store_true", help="正式交易也加上第 9 條件（收盤位於 POC 附近）")
    r.add_argument("--poc-lookback", type=int, default=125, help="成交量分佈回看交易日數（125≈26週、250≈52週）")
    r.add_argument("--poc-tol", type=float, default=3.0, help="收盤距 POC 容許範圍（%%）")
    r.add_argument("--no-poc-above", action="store_true", help="「價值區內且高於 POC」不算符合")
    r.add_argument("--workers", type=int, default=0,
                   help="平行行程數（預設 0＝自動：CPU 核心數 − 1，最多 8；1＝不平行）。結果與行程數無關")
    a = ap.parse_args()
    if a.cmd == "fetch":
        fetch_yahoo(a.start) if a.source == "yahoo" else fetch_all(a.start)
    elif a.cmd == "fetch-index":
        _load_token()
        from market_regime import fetch_taiex
        path = fetch_taiex(a.start)
        print(f"加權指數：{path}（{len(pd.read_csv(path))} 天）")
    elif a.cmd == "compare":
        df = compare_sources()
        OUT.mkdir(parents=True, exist_ok=True)
        df.to_csv(OUT / "compare_sources.csv", index=False, encoding="utf-8-sig")
        print(f"重疊 {len(df)} 檔；結果：{OUT / 'compare_sources.csv'}")
        if len(df):
            print(df.describe().round(3).to_string())
    else:
        codes = {f.name[:4] for f in PRICES.glob("*.csv.gz") if f.stat().st_size > 10} if a.overlap else None
        tag = "_overlap" if a.overlap else ""
        from local_screener import Screen103Params
        p = Screen103Params(poc_filter=a.poc_filter, poc_lookback=a.poc_lookback, poc_tol=a.poc_tol,
                            poc_allow_above=not a.no_poc_above)
        s = run(a.start, a.end, a.source, codes=codes, tag=tag, p=p, workers=a.workers or _auto_workers())
        print(json.dumps({k: s[k] for k in ("資料來源", "期間", "股票池", "訊號數", "可交易筆數")}, ensure_ascii=False))
        if s.get("POC 比較"):
            cols = ["訊號數", "10日勝率(%)", "10日平均(%)", "10日超額平均(%)", "20日勝率(%)", "20日平均(%)", "20日超額平均(%)"]
            tbl = pd.DataFrame({k: {c: v.get(c) for c in cols} for k, v in s["POC 比較"].items()}).T
            print("\nPOC 比較（隔日開盤進場、含成本；超額＝減去同日全市場平均）：")
            print(tbl.to_string())
        print_regime(s)
        print(f"結果：{OUT / (a.source + tag)}")


if __name__ == "__main__":
    main()
