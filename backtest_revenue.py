# backtest_revenue.py
"""
月營收選股／四條件選股回測（月調倉）

用法（在專案資料夾的 cmd）：
    .venv-mcp\\Scripts\\python backtest_revenue.py fetch          # 抓歷史月營收彙總表＋候選股現金流量表（需網路；可中斷續抓）
    .venv-mcp\\Scripts\\python backtest_revenue.py fetch --no-ocf # 只抓月營收（不測第 ④ 關）
    .venv-mcp\\Scripts\\python backtest_revenue.py run            # 離線回測，結果寫到 mcp_output/backtest_revenue/

設計：
- 選股：每個資料月份 ym，呼叫 revenue_screener.screen_month（和實際選股同一個函式）；
  資料來自 .cache/bt_rev/mops/（公開資訊觀測站每月營業收入彙總表）。
- 不偷看未來：月營收法定在次月 10 日前公告 → 換股日＝次月 11 日起的第一個交易日，開盤買進；
  第 ③ 關均線用換股日前一個交易日的收盤（原始價，和實際選股相同）；
  第 ④ 關現金流只用換股日前「已過法定公告期限」的季報（Q1 5/15、Q2 8/14、Q3 11/14、Q4 隔年 3/31）。
- 第 ① 關大戶持股無法回測：歷史週資料需要 FinMind Backer 以上方案。四條件回測＝② ③ ④。
- 持有到下一個換股日開盤；每月等權重。成本：換股時依權重變動扣（買進 0.1425%、賣出 0.1425%＋證交稅 0.3%）。
  開盤即漲停（≥ 前一日收盤 × 1.095）視為買不到。當月沒有入選股票 → 空手（報酬 0）。
- 基準：同一換股日、價格資料庫裡全部股票等權持有到下一個換股日。
- 另外對每筆入選做固定持有 20／60 日（隔日開盤進場、含來回成本），和同日全市場比較超額報酬。
- 股價：.cache/bt103/prices_yahoo/（backtest_103.py fetch --source yahoo 抓的日線，Yahoo 還原價）。
- 已知偏誤：股票池為目前仍上市櫃的普通股（存活者偏誤）；月營收用公告當時的數字（之後的更正不回溯）。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import time
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

import backtest_103 as bt
import revenue_screener as rs
from quality_screener import QualityParams, ma_aligned, ocf_rising, revenue_accelerating
from revenue_screener import RevenueParams

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".cache" / "bt_rev"
MOPS_DIR = CACHE / "mops"
OCF_DIR = CACHE / "ocf"
OUT = ROOT / "mcp_output" / "backtest_revenue"
ANNOUNCE_DAY = 11                    # 次月 11 日起才確定全部公告
COST_BUY = 0.001425
COST_SELL = 0.001425 + 0.003
from services import REV_MIN_VOL_LOTS, REV_TOP_N   # noqa: E402  和選股頁「回測驗證版」同一組設定

TOP_N = REV_TOP_N                    # 排名版：每月只買「最弱月超越前高」最高的 N 檔（選股頁的預設排序）
MIN_VOL_LOTS = int(REV_MIN_VOL_LOTS) # 排名版＋流動性：換股前 20 日均量至少幾張
RANKED = [f"月營收前{TOP_N}", f"月營收前{TOP_N}＋均量≥{MIN_VOL_LOTS}張"]
LEVELS = ["月營收選股", "＋②營收不減速", "＋②③均線多頭", "四條件（②③④）", *RANKED]
HOLDS = (20, 60)


# ──────────────────────────────────────────────────────────────────────────────
# 資料：月營收彙總表
# ──────────────────────────────────────────────────────────────────────────────
def _ym_range(start: int, end: int) -> list[int]:
    out, ym = [], start
    while ym <= end:
        out.append(ym)
        ym = rs._shift(ym, 1)
    return out


def mops_path(ym: int) -> Path:
    return MOPS_DIR / f"{ym}.pkl"


def load_mops(year: int, month: int) -> pd.DataFrame:
    """離線版 fetch_mops_month：讀 .cache/bt_rev/mops/；沒有檔案回傳空表。"""
    f = mops_path(year * 100 + month)
    return pd.read_pickle(f) if f.exists() else pd.DataFrame()


@contextlib.contextmanager
def offline_mops():
    """回測期間讓 revenue_screener 讀本機快取，並把它的進度輸出關掉。"""
    orig = rs.fetch_mops_month
    rs.fetch_mops_month = load_mops
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            yield
    finally:
        rs.fetch_mops_month = orig


def fetch_mops_history(start_year: int = 2015, refresh_recent: int = 2) -> list[int]:
    """抓 start_year/01 起每個月的彙總表到 .cache/bt_rev/mops/。已存在的跳過（最近 refresh_recent 個月重抓）。"""
    MOPS_DIR.mkdir(parents=True, exist_ok=True)
    today = date.today()
    end = rs._shift(today.year * 100 + today.month, -1)
    yms = _ym_range(start_year * 100 + 1, end)
    recent = set(yms[-refresh_recent:])
    got = []
    t0 = time.time()
    for i, ym in enumerate(yms, 1):
        f = mops_path(ym)
        if f.exists() and ym not in recent:
            got.append(ym)
            continue
        try:
            df = rs.fetch_mops_month.__wrapped__(ym // 100, ym % 100) if hasattr(rs.fetch_mops_month, "__wrapped__") \
                else rs.fetch_mops_month(ym // 100, ym % 100)
        except rs.ScreenerError as e:                     # 單月失敗不中斷，下次 fetch 會續抓
            print(f"  {ym // 100}/{ym % 100:02d}：{e}", flush=True)
            continue
        if df.empty:
            print(f"  {ym // 100}/{ym % 100:02d}：沒有資料（可能尚未公告）", flush=True)
            continue
        df.to_pickle(f)
        got.append(ym)
        print(f"  {ym // 100}/{ym % 100:02d}：{len(df)} 家（{i}/{len(yms)}，{(time.time() - t0) / 60:.1f} 分鐘）", flush=True)
    return got


def available_months() -> list[int]:
    return sorted(int(f.stem) for f in MOPS_DIR.glob("*.pkl")) if MOPS_DIR.exists() else []


# ──────────────────────────────────────────────────────────────────────────────
# 資料：現金流量表（第 ④ 關）
# ──────────────────────────────────────────────────────────────────────────────
def ocf_path(code: str) -> Path:
    return OCF_DIR / f"{code}.csv"


def load_ocf(code: str) -> pd.Series | None:
    """營業現金流（年初至今累計）；沒抓過回傳 None，抓過但沒資料回傳空 Series。"""
    f = ocf_path(code)
    if not f.exists():
        return None
    df = pd.read_csv(f, parse_dates=["date"])
    return pd.Series(df["value"].to_numpy(dtype=float), index=df["date"]).sort_index()


def fetch_ocf_history(codes: list[str], start: str = "2015-06-01") -> tuple[int, int]:
    """逐檔抓 FinMind 現金流量表（營業活動淨現金流）。已抓過的跳過；額度用完就停（重跑會續抓）。"""
    import finmind_client
    from quality_screener import OCF_TYPES
    bt._load_token()
    OCF_DIR.mkdir(parents=True, exist_ok=True)
    todo = [c for c in codes if not ocf_path(c).exists()]
    print(f"現金流量表：{len(codes)} 檔候選股，已有 {len(codes) - len(todo)} 檔，要抓 {len(todo)} 檔", flush=True)
    done = 0
    for i, code in enumerate(todo, 1):
        try:
            df = finmind_client.fetch("TaiwanStockCashFlowsStatement", code, start)
        except finmind_client.FinMindError as e:
            if e.kind == "rate_limit":
                print(f"FinMind 額度用完，已抓 {done} 檔；稍後重跑 fetch 會從這裡繼續。", flush=True)
                return done, len(todo) - done
            print(f"  {code}：{e}", flush=True)
            continue
        out = pd.DataFrame(columns=["date", "value"])
        if not df.empty:
            for t in OCF_TYPES:
                sub = df[df["type"] == t]
                if not sub.empty:
                    out = pd.DataFrame({"date": sub["date"], "value": pd.to_numeric(sub["value"], errors="coerce")})
                    break
        out.to_csv(ocf_path(code), index=False)          # 沒資料也存空檔，避免重抓
        done += 1
        if i % 25 == 0:
            print(f"  {i}/{len(todo)}", flush=True)
    return done, 0


def ocf_asof(cum: pd.Series, when: pd.Timestamp) -> pd.Series:
    """只保留 when 之前已過法定公告期限的季報（Q1 5/15、Q2 8/14、Q3 11/14、Q4 隔年 3/31）。"""
    if cum is None or cum.empty:
        return pd.Series(dtype=float)
    q = pd.PeriodIndex(cum.index, freq="Q")
    deadline = [pd.Timestamp(p.year + 1, 3, 31) if p.quarter == 4 else
                pd.Timestamp(p.year, {1: 5, 2: 8, 3: 11}[p.quarter], {1: 15, 2: 14, 3: 14}[p.quarter]) for p in q]
    return cum[np.array(deadline) < when]


# ──────────────────────────────────────────────────────────────────────────────
# 股價
# ──────────────────────────────────────────────────────────────────────────────
def load_panel(folder: Path | None = None, codes: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """寬表（index＝日期、欄＝代碼）：還原開盤／收盤（疑似錯誤資料前後為 NaN）、原始開盤／收盤。"""
    folder = folder or bt.PRICES_YAHOO
    files = sorted(folder.glob("*.csv.gz"))
    ao, ac, ro, rc, v20 = {}, {}, {}, {}, {}
    for f in files:
        code = f.name[:4]
        if codes is not None and code not in codes:
            continue
        raw = bt.load_prices(code, folder)
        if raw is None or len(raw) < 60:
            continue
        adj = bt.adjusted_yahoo(raw)
        bad = bt.yahoo_taint(raw["adj_close"])
        ao[code] = adj["open"].where(~bad)
        ac[code] = adj["close"].where(~bad)
        ro[code], rc[code] = raw["open"], raw["close"]
        v20[code] = (raw["volume"] / 1000).rolling(20, min_periods=20).mean()   # 20 日均量（張），到當天收盤
    return {k: pd.DataFrame(v).sort_index() for k, v in
            (("ao", ao), ("ac", ac), ("ro", ro), ("rc", rc), ("v20", v20))}


def rebalance_date(ym: int, cal: pd.DatetimeIndex) -> pd.Timestamp | None:
    """資料月份 ym 的換股日：次月 11 日起的第一個交易日（和選股頁的換股清單同一個函式）。"""
    from services import revenue_rebalance_date
    return revenue_rebalance_date(ym, cal)


# ──────────────────────────────────────────────────────────────────────────────
# 回測
# ──────────────────────────────────────────────────────────────────────────────
def select_month(ym: int, rp: RevenueParams, qp: QualityParams, panel: dict, R: pd.Timestamp,
                 use_ocf: bool) -> tuple[pd.DataFrame, dict]:
    """某資料月份的入選股與各關結果（每檔一列：代碼、名稱、L0～L3 是否通過、未通過原因）。"""
    with offline_mops():
        matches, _, _, n_univ, _ = rs.screen_month(ym // 100, ym % 100, rp)
    info = {"全市場家數": n_univ, "月營收入選": len(matches)}
    if matches.empty:
        return pd.DataFrame(columns=["代碼", "名稱", *LEVELS]), info
    cal = panel["rc"].index
    t = cal[cal.searchsorted(R) - 1]                                      # 換股日前一個交易日
    rows = []
    for r in matches.to_dict("records"):
        code = str(r["代碼"]).strip()
        rec = {"代碼": code, "名稱": r.get("名稱"), "有股價": code in panel["rc"].columns, LEVELS[0]: True,
               "年增(%)": r.get("年增(%)"), "最弱月超越前高(%)": r.get("最弱月超越前高(%)")}
        l1 = revenue_accelerating(r, qp.accel_months)
        l2 = False
        if l1 and rec["有股價"]:
            close = panel["rc"][code].loc[:t].dropna()
            l2 = bool(ma_aligned(close).get("pass"))
        l3 = None
        if l2 and use_ocf:
            cum = load_ocf(code)
            l3 = None if cum is None else bool(ocf_rising(ocf_asof(cum, R), qp.ocf_quarters).get("pass"))
        rec.update({LEVELS[1]: l1, LEVELS[2]: l2, LEVELS[3]: bool(l3) if l3 is not None else False,
                    "現金流缺資料": l2 and use_ocf and l3 is None,
                    "均量20(張)": float(panel["v20"][code].loc[:t].iloc[-1]) if rec["有股價"] else np.nan})
        rows.append(rec)
    return pd.DataFrame(rows), info


def mark_ranked(sel: pd.DataFrame, top_n: int = TOP_N, min_vol: float = MIN_VOL_LOTS) -> pd.DataFrame:
    """排名版：可交易的月營收入選股中，「最弱月超越前高」最高的 top_n 檔（另一版先濾掉均量不足的）。"""
    sel = sel.copy()
    ok = sel[sel["可交易"]].sort_values("最弱月超越前高(%)", ascending=False)
    sel[RANKED[0]] = sel.index.isin(ok.head(top_n).index)
    liq = ok[ok["均量20(張)"] >= min_vol]
    sel[RANKED[1]] = sel.index.isin(liq.head(top_n).index)
    return sel


def _period_returns(panel: dict, R: pd.Timestamp, R2: pd.Timestamp) -> pd.Series:
    """R 開盤買進、R2 開盤賣出的還原報酬（R2 沒有開盤價就用 R2 前最後一個收盤）；R 沒價格為 NaN。"""
    ao, ac = panel["ao"], panel["ac"]
    entry = ao.loc[R]
    exit_ = ao.loc[R2] if R2 in ao.index else pd.Series(np.nan, index=ao.columns)
    last_close = ac.loc[:R2].iloc[:-1].ffill().iloc[-1] if R2 in ac.index else ac.loc[:R2].ffill().iloc[-1]
    exit_ = exit_.fillna(last_close)
    return exit_ / entry - 1


def _fixed_hold(panel: dict, R: pd.Timestamp, H: int) -> pd.Series:
    """R 開盤進場、持有 H 日（第 H 個交易日收盤出場），含來回成本。資料不足為 NaN。"""
    ao, ac = panel["ao"], panel["ac"]
    i = ao.index.get_loc(R)
    if i + H - 1 >= len(ac.index):
        return pd.Series(np.nan, index=ao.columns)
    return ac.iloc[i + H - 1] / ao.loc[R] - 1 - bt.COST


def run(start_ym: int = 201901, end_ym: int | None = None, rp: RevenueParams | None = None,
        qp: QualityParams | None = None, use_ocf: bool = True, panel: dict | None = None,
        out_dir: Path | None = None) -> dict:
    rp, qp = rp or RevenueParams(), qp or QualityParams()
    panel = panel or load_panel()
    cal = panel["ao"].index
    months = [ym for ym in available_months() if ym >= start_ym and (end_ym is None or ym <= end_ym)]
    sched = [(ym, rebalance_date(ym, cal)) for ym in months]
    sched = [(ym, R) for ym, R in sched if R is not None]
    out_dir = out_dir or OUT
    out_dir.mkdir(parents=True, exist_ok=True)

    picks, monthly, skipped = [], [], []
    prev_w = {lv: {} for lv in LEVELS}
    for k, (ym, R) in enumerate(sched):
        R2 = sched[k + 1][1] if k + 1 < len(sched) else None
        try:
            sel, info = select_month(ym, rp, qp, panel, R, use_ocf)
        except rs.ScreenerError as e:                                     # 缺彙總表 → 這個月不換股
            skipped.append({"資料月份": ym, "原因": str(e)})
            continue
        t = cal[cal.searchsorted(R) - 1]
        limit_up = panel["ro"].loc[R] >= panel["rc"].loc[t] * bt.LIMIT_UP_OPEN
        per = _period_returns(panel, R, R2) if R2 is not None else None
        fixed = {H: _fixed_hold(panel, R, H) for H in HOLDS}
        valid = panel["ao"].loc[R].notna()
        row = {"資料月份": ym, "換股日": R.date(), "下次換股日": R2.date() if R2 is not None else None, **info,
               "基準報酬(%)": float(per[valid].mean() * 100) if per is not None else np.nan,
               "基準檔數": int(valid.sum())}
        if not sel.empty:
            sel = sel.assign(資料月份=ym, 換股日=R.date())
            ok = sel["有股價"] & sel["代碼"].map(lambda c: bool(valid.get(c, False)) and not bool(limit_up.get(c, False)))
            sel["可交易"] = ok
            sel = mark_ranked(sel)
            sel["持有到下次換股(%)"] = sel["代碼"].map(lambda c: per.get(c, np.nan) * 100 if per is not None else np.nan)
            for H in HOLDS:
                sel[f"持有{H}日(%)"] = sel["代碼"].map(lambda c, H=H: fixed[H].get(c, np.nan) * 100)
                sel[f"基準{H}日(%)"] = float(fixed[H][valid].mean() * 100)
            picks.append(sel)
        for lv in LEVELS:
            codes = sel.loc[sel[lv] & sel["可交易"], "代碼"].tolist() if not sel.empty else []
            w = {c: 1 / len(codes) for c in codes}
            old = prev_w[lv]
            buy = sum(max(0.0, w.get(c, 0) - old.get(c, 0)) for c in set(w) | set(old))
            sell = sum(max(0.0, old.get(c, 0) - w.get(c, 0)) for c in set(w) | set(old))
            gross = float(np.nanmean([per[c] for c in codes])) if (codes and per is not None) else 0.0
            row[f"{lv}｜檔數"] = len(codes)
            row[f"{lv}｜報酬(%)"] = (gross - buy * COST_BUY - sell * COST_SELL) * 100 if per is not None else np.nan
            prev_w[lv] = w
        monthly.append(row)

    M = pd.DataFrame(monthly)
    P = pd.concat(picks, ignore_index=True) if picks else pd.DataFrame()
    M.to_csv(out_dir / "monthly.csv", index=False, encoding="utf-8-sig")
    P.to_csv(out_dir / "picks.csv", index=False, encoding="utf-8-sig")
    summary = {"期間": [str(sched[0][1].date()) if sched else None, str(M["換股日"].iloc[-1]) if len(M) else None],
               "資料月份": [months[0] if months else None, months[-1] if months else None],
               "換股次數": int(M["基準報酬(%)"].notna().sum()) if len(M) else 0, "略過月份": skipped,
               "股票池(有股價)": int(panel["ao"].shape[1]), "測試第④關": use_ocf,
               "現金流缺資料筆數": int(P["現金流缺資料"].sum()) if len(P) else 0,
               "成本": "買 0.1425%、賣 0.4425%（依換股權重變動）；固定持有含來回 0.585%",
               "說明": ("換股日＝資料月份次月 11 日起第一個交易日開盤；①大戶持股無法回測（需 FinMind Backer 方案）；"
                        f"排名版＝月營收入選中「最弱月超越前高」最高的 {TOP_N} 檔"),
               "params": {"revenue": asdict(rp), "quality": asdict(qp)}}
    if M.empty or M["基準報酬(%)"].notna().sum() < 3:
        _dump(summary, out_dir)
        return summary
    summary["月調倉"] = {lv: monthly_stats(M, lv) for lv in LEVELS}
    summary["基準(全市場等權月調倉)"] = _bench_stats(M)
    summary["逐年報酬(%)"] = yearly_table(M)
    summary["固定持有"] = {lv: hold_stats(P[P[lv] & P["可交易"]]) for lv in LEVELS} if len(P) else {}
    summary["大盤狀態"] = regime_table(M, panel)
    summary["穩健性"] = {lv: robustness(M, P[P[lv] & P["可交易"]] if len(P) else P, lv) for lv in LEVELS}
    if len(P) and M["基準報酬(%)"].notna().sum() > WARMUP + 3:
        summary["持有期與出場"] = exit_study(M, P, panel, out_dir)
    _dump(summary, out_dir)
    return summary


# ──────────────────────────────────────────────────────────────────────────────
# 持有期與出場（以排名版＋流動性為基礎）
# ──────────────────────────────────────────────────────────────────────────────
WARMUP = 2                           # 前 2 期（持有 3 個月的暖機）不列入比較，各版本用同一段期間


def simulate_positions(panel: dict, Rs: list, cohorts: list[list[str]], hold: int = 1,
                       stop: float | None = None) -> pd.DataFrame:
    """
    每月一批（cohort）：第 k 個換股日開盤等權買進 cohorts[k]，每批占資金 1/hold、持有 hold 個月（重疊持有）。
    stop：自進場價下跌 stop（例 0.10）且收盤跌破時，隔日開盤賣出，該部位剩下的期間改持現金。
    權重每月拉回目標（不讓部位隨漲跌漂移）；成本依每月權重變動（買 0.1425%、賣 0.4425%）與停損賣出計算。
    回傳每期：毛報酬、買進／賣出換手、淨報酬、部位數。
    """
    ao, ac = panel["ao"], panel["ac"]
    cal = ao.index
    AO, AC = ao.to_numpy(float), ac.to_numpy(float)
    col = {c: i for i, c in enumerate(ao.columns)}
    loc = [cal.get_loc(pd.Timestamp(R)) for R in Rs]
    positions, rows, prev_w = [], [], {}
    for k in range(len(Rs) - 1):
        a, b = loc[k], loc[k + 1]
        codes = [c for c in dict.fromkeys(cohorts[k]) if c in col and not np.isnan(AO[a, col[c]])]
        for c in codes:
            positions.append({"c": c, "j": k, "w": 1 / hold / len(codes), "entry": AO[a, col[c]], "stopped": False})
        active = [q for q in positions if q["j"] <= k < q["j"] + hold and not q["stopped"]]
        w_start: dict[str, float] = {}
        for q in active:
            w_start[q["c"]] = w_start.get(q["c"], 0.0) + q["w"]
        gross, stop_sell = 0.0, 0.0
        for q in active:
            i = col[q["c"]]
            start = AO[a, i]
            exit_px = None
            if stop:
                path = AC[a:b, i]
                hit = np.flatnonzero(path <= q["entry"] * (1 - stop))
                if len(hit):
                    d = a + int(hit[0])
                    nxt = AO[d + 1, i] if d + 1 < len(cal) else np.nan
                    exit_px = nxt if not np.isnan(nxt) else AC[d, i]
                    q["stopped"] = True
                    stop_sell += q["w"]
            if exit_px is None:
                exit_px = AO[b, i]
                if np.isnan(exit_px):                                     # 停牌／下市：持有期間最後收盤
                    seg = AC[a:b, i]
                    seg = seg[~np.isnan(seg)]
                    exit_px = seg[-1] if len(seg) else start
            gross += q["w"] * (exit_px / start - 1)
        keys = set(w_start) | set(prev_w)
        buy = sum(max(0.0, w_start.get(c, 0) - prev_w.get(c, 0)) for c in keys)
        sell = sum(max(0.0, prev_w.get(c, 0) - w_start.get(c, 0)) for c in keys) + stop_sell
        prev_w = {}
        for q in active:
            if not q["stopped"]:
                prev_w[q["c"]] = prev_w.get(q["c"], 0.0) + q["w"]
        rows.append({"換股日": Rs[k], "毛報酬": gross, "買進換手": buy, "賣出換手": sell,
                     "淨報酬": gross - buy * COST_BUY - sell * COST_SELL, "部位數": len(w_start)})
    return pd.DataFrame(rows)


def buffer_cohorts(P: pd.DataFrame, months: list[int], top_n: int = TOP_N, keep_rank: int = 2 * TOP_N,
                   min_vol: float = MIN_VOL_LOTS) -> list[list[str]]:
    """緩衝規則：買排名前 top_n；已持有的只要仍在前 keep_rank 名就續抱，跌出才賣，再補到 top_n 檔。"""
    held: list[str] = []
    out = []
    for ym in months:
        g = P[(P["資料月份"] == ym) & P["可交易"] & (P["均量20(張)"] >= min_vol)]
        ranked = list(g.sort_values("最弱月超越前高(%)", ascending=False)["代碼"])
        keep = [c for c in held if c in ranked[:keep_rank]]
        held = keep + [c for c in ranked if c not in keep][:max(0, top_n - len(keep))]
        out.append(list(held))
    return out


def _variant_stats(d: pd.DataFrame, bench: pd.Series) -> dict:
    d = d.iloc[WARMUP:].reset_index(drop=True)
    b = bench.iloc[WARMUP:WARMUP + len(d)].reset_index(drop=True)
    r = d["淨報酬"]
    ex = r - b
    days = (pd.Timestamp(d["換股日"].iloc[-1]) - pd.Timestamp(d["換股日"].iloc[0])).days + 30
    yrs = days / 365.25
    yr = pd.to_datetime(d["換股日"]).dt.year
    yearly = pd.DataFrame({"r": r, "b": b, "y": yr}).groupby("y")[["r", "b"]].apply(
        lambda g: (1 + g["r"]).prod() - (1 + g["b"]).prod())
    return {"年化報酬(%)": round(_ann(r, yrs), 1), "基準年化(%)": round(_ann(b, yrs), 1),
            "年化超額(百分點)": round(_ann(r, yrs) - _ann(b, yrs), 1),
            "月超額t值": round(float(ex.mean() / ex.std(ddof=1) * np.sqrt(len(ex))), 2),
            "正超額年數": f"{int((yearly > 0).sum())}/{len(yearly)}",
            "最大回撤(%)(月資料)": round(_mdd(r), 1), "月報酬波動(%)": round(float(r.std(ddof=1) * 100), 2),
            "平均月換手(%)": round(float(d["買進換手"].mean() * 100), 1),
            "年成本(%)": round(float((d["毛報酬"] - d["淨報酬"]).mean() * 12 * 100), 2),
            "平均部位數": round(float(d["部位數"].mean()), 1),
            "2022年報酬(%)": round(float(((1 + r[yr == 2022]).prod() - 1) * 100), 1) if (yr == 2022).any() else None}


def exit_study(M: pd.DataFrame, P: pd.DataFrame, panel: dict, out_dir: Path | None = None) -> dict:
    """以「排名前 N＋均量」為選股，比較持有期（1／2／3 個月）、緩衝續抱、停損。各版本同一段期間（去掉前 2 期）。"""
    m = M.copy()
    Rs = [pd.Timestamp(x) for x in m["換股日"]]
    months = list(m["資料月份"])
    lv = RANKED[1]
    base = [list(P.loc[(P["資料月份"] == ym) & P[lv].astype(bool), "代碼"]) for ym in months]
    bench = (m["基準報酬(%)"] / 100).iloc[:-1].reset_index(drop=True)
    variants = {
        "每月換股（現行）": (base, 1, None),
        "持有2個月（每月買一批）": (base, 2, None),
        "持有3個月（每月買一批）": (base, 3, None),
        f"緩衝：跌出前{2 * TOP_N}才賣": (buffer_cohorts(P, months), 1, None),
        "每月換股＋停損10%": (base, 1, 0.10),
        "每月換股＋停損15%": (base, 1, 0.15),
        "持有3個月＋停損15%": (base, 3, 0.15),
    }
    res, curves = {}, {}
    for name, (coh, hold, stop) in variants.items():
        d = simulate_positions(panel, Rs, coh, hold, stop)
        res[name] = _variant_stats(d, bench)
        curves[name] = d["淨報酬"].to_numpy()
    if out_dir is not None:
        pd.DataFrame({"換股日": Rs[:-1], "基準": bench.to_numpy(), **curves}).to_csv(
            out_dir / "exit_study.csv", index=False, encoding="utf-8-sig")
    return {"選股": f"{lv}（每月）", "比較期間": f"去掉前 {WARMUP} 期（持有 3 個月的暖機），共 {len(bench) - WARMUP} 期",
            "說明": "停損：收盤跌破進場價 ×(1−停損%) 時隔日開盤賣出，該部位剩下的期間持現金；權重每月拉回目標",
            "結果": res}


def _dump(summary: dict, out_dir: Path) -> None:
    with open(out_dir / "summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1, default=str)


# ──────────────────────────────────────────────────────────────────────────────
# 統計
# ──────────────────────────────────────────────────────────────────────────────
def _years(M: pd.DataFrame) -> float:
    d0, d1 = pd.Timestamp(M["換股日"].iloc[0]), pd.Timestamp(M["下次換股日"].dropna().iloc[-1])
    return max((d1 - d0).days / 365.25, 1e-9)


def _ann(r: pd.Series, yrs: float) -> float:
    return float((1 + r).prod() ** (1 / yrs) - 1) * 100


def _mdd(r: pd.Series) -> float:
    eq = (1 + r).cumprod()
    return float((eq / eq.cummax() - 1).min()) * 100


def monthly_stats(M: pd.DataFrame, lv: str) -> dict:
    m = M.dropna(subset=["基準報酬(%)"])
    r, b = m[f"{lv}｜報酬(%)"] / 100, m["基準報酬(%)"] / 100
    n = m[f"{lv}｜檔數"]
    ex = r - b
    held = n > 0
    yrs = _years(m)
    t = float(ex.mean() / ex.std(ddof=1) * np.sqrt(len(ex))) if ex.std(ddof=1) > 0 else None
    return {"月數": int(len(m)), "有持股月數": int(held.sum()), "平均持股檔數": round(float(n[held].mean()), 1) if held.any() else 0,
            "年化報酬(%)": round(_ann(r, yrs), 1), "基準年化(%)": round(_ann(b, yrs), 1),
            "年化超額(百分點)": round(_ann(r, yrs) - _ann(b, yrs), 1),
            "月超額平均(%)": round(float(ex.mean() * 100), 2), "月超額t值": round(t, 2) if t is not None else None,
            "贏過基準的月份(%)": round(float((ex[held] > 0).mean() * 100), 1) if held.any() else None,
            "最大回撤(%)(月資料)": round(_mdd(r), 1), "基準最大回撤(%)": round(_mdd(b), 1),
            "月報酬波動(%)": round(float(r.std(ddof=1) * 100), 2)}


def _bench_stats(M: pd.DataFrame) -> dict:
    m = M.dropna(subset=["基準報酬(%)"])
    b = m["基準報酬(%)"] / 100
    return {"年化報酬(%)": round(_ann(b, _years(m)), 1), "最大回撤(%)(月資料)": round(_mdd(b), 1),
            "平均檔數": round(float(m["基準檔數"].mean()))}


def yearly_table(M: pd.DataFrame) -> dict:
    m = M.dropna(subset=["基準報酬(%)"]).copy()
    m["年"] = pd.to_datetime(m["換股日"]).dt.year
    out = {}
    for y, g in m.groupby("年"):
        row = {"基準": round(float(((1 + g["基準報酬(%)"] / 100).prod() - 1) * 100), 1)}
        for lv in LEVELS:
            row[lv] = round(float(((1 + g[f"{lv}｜報酬(%)"] / 100).prod() - 1) * 100), 1)
            row[lv + "｜平均檔數"] = round(float(g[f"{lv}｜檔數"].mean()), 1)
        out[int(y)] = row
    return out


def hold_stats(g: pd.DataFrame) -> dict:
    out = {"筆數": int(len(g)), "股票數": int(g["代碼"].nunique()) if len(g) else 0}
    for H in HOLDS:
        r, b = g[f"持有{H}日(%)"].to_numpy(float), g[f"基準{H}日(%)"].to_numpy(float)
        ok = ~np.isnan(r) & ~np.isnan(b)
        st = bt._stats(r / 100)
        out[f"{H}日勝率(%)"] = st.get("勝率(%)")
        out[f"{H}日平均(%)"] = st.get("平均(%)")
        out[f"{H}日中位數(%)"] = st.get("中位數(%)")
        out[f"{H}日超額平均(%)"] = round(float((r[ok] - b[ok]).mean()), 2) if ok.any() else None
        out[f"{H}日超額中位數(%)"] = round(float(np.median(r[ok] - b[ok])), 2) if ok.any() else None
        out[f"{H}日贏過全市場(%)"] = round(float((r[ok] > b[ok]).mean() * 100), 1) if ok.any() else None
    return out


def regime_table(M: pd.DataFrame, panel: dict) -> dict:
    """依換股日前一個交易日的大盤狀態分組：月超額平均、月數。"""
    from market_regime import load_taiex, regimes, equal_weight_index
    idx = {}
    tx = load_taiex()
    if tx is not None:
        idx["加權指數"] = regimes(tx)
    d1 = panel["ac"].pct_change(fill_method=None).mean(axis=1)
    idx["全市場等權指數"] = regimes(equal_weight_index(d1))
    m = M.dropna(subset=["基準報酬(%)"])
    cal = panel["ac"].index
    t = [cal[cal.searchsorted(pd.Timestamp(R)) - 1] for R in m["換股日"]]
    out = {}
    for name, Rg in idx.items():
        st = Rg["state"].reindex(pd.DatetimeIndex(t), method="ffill").to_numpy()
        res = {}
        for s in ("多頭", "盤整", "空頭"):
            g = m[st == s]
            res[s] = {"月數": int(len(g)), "基準月平均(%)": round(float(g["基準報酬(%)"].mean()), 2) if len(g) else None,
                      **{f"{lv}｜月超額平均(%)": round(float((g[f'{lv}｜報酬(%)'] - g['基準報酬(%)']).mean()), 2)
                         if len(g) else None for lv in LEVELS}}
        out[name] = res
    return out


def robustness(M: pd.DataFrame, g: pd.DataFrame, lv: str, n_boot: int = 2000, seed: int = 0) -> dict:
    """月超額的 bootstrap 95% 區間、拿掉最好的一年、拿掉最好 1% 的入選股（60 日超額）。"""
    m = M.dropna(subset=["基準報酬(%)"]).copy()
    ex = ((m[f"{lv}｜報酬(%)"] - m["基準報酬(%)"]) / 100).to_numpy()
    if len(ex) < 6:
        return {}
    rng = np.random.default_rng(seed)
    boots = [ex[rng.integers(0, len(ex), len(ex))].mean() for _ in range(n_boot)]
    lo, hi = np.percentile(boots, [2.5, 97.5]) * 100
    m["年"] = pd.to_datetime(m["換股日"]).dt.year
    m["ex"] = ex
    yearly = m.groupby("年")["ex"].mean()
    best = int(yearly.idxmax())
    out = {"月超額平均(%)": round(float(ex.mean() * 100), 2), "月超額95%區間": [round(float(lo), 2), round(float(hi), 2)],
           "正超額年數": f"{int((yearly > 0).sum())}/{len(yearly)}", "最好的一年": best,
           "拿掉最好一年後月超額(%)": round(float(m.loc[m["年"] != best, "ex"].mean() * 100), 2)}
    if len(g):
        x = (g["持有60日(%)"] - g["基準60日(%)"]).dropna().sort_values()
        if len(x) >= 20:
            k = max(1, int(len(x) * 0.01))
            out["60日超額平均(%)"] = round(float(x.mean()), 2)
            out["拿掉最好1%後60日超額(%)"] = round(float(x.iloc[:-k].mean()), 2)
            out["拿掉的筆數"] = k
            out["60日超額中位數(%)"] = round(float(x.median()), 2)
    return out


def print_summary(s: dict) -> None:
    if "月調倉" not in s:
        print("交易月份不足，沒有統計。")
        return
    print(f"\n期間 {s['期間'][0]} ～ {s['期間'][1]}，換股 {s['換股次數']} 次；基準（全市場等權）年化 "
          f"{s['基準(全市場等權月調倉)']['年化報酬(%)']}%、最大回撤 {s['基準(全市場等權月調倉)']['最大回撤(%)(月資料)']}%")
    cols = ["有持股月數", "平均持股檔數", "年化報酬(%)", "年化超額(百分點)", "月超額平均(%)", "月超額t值",
            "贏過基準的月份(%)", "最大回撤(%)(月資料)"]
    print("\n月調倉（每月等權、持有到下次換股）：")
    print(pd.DataFrame({k: {c: v.get(c) for c in cols} for k, v in s["月調倉"].items()}).T.to_string())
    print("\n逐年報酬(%)：")
    yt = pd.DataFrame(s["逐年報酬(%)"]).T
    print(yt[["基準", *LEVELS]].to_string())
    if s.get("固定持有"):
        cols = ["筆數", "20日平均(%)", "20日超額平均(%)", "60日平均(%)", "60日超額平均(%)", "60日超額中位數(%)", "60日贏過全市場(%)"]
        print("\n每筆入選固定持有（換股日開盤進場、含成本）：")
        print(pd.DataFrame({k: {c: v.get(c) for c in cols} for k, v in s["固定持有"].items()}).T.to_string())
    print("\n穩健性：")
    print(pd.DataFrame(s["穩健性"]).T.to_string())
    for name, res in s["大盤狀態"].items():
        print(f"\n依{name}狀態（換股日前一交易日）：")
        print(pd.DataFrame(res).T.to_string())
    if s.get("持有期與出場"):
        es = s["持有期與出場"]
        print(f"\n持有期與出場（選股：{es['選股']}；{es['比較期間']}）：")
        print(pd.DataFrame(es["結果"]).T.to_string())
    if s.get("略過月份"):
        print(f"\n略過 {len(s['略過月份'])} 個月（缺彙總表）：{[x['資料月份'] for x in s['略過月份']]}")


def candidate_codes(start_ym: int = 201901, rp: RevenueParams | None = None,
                    qp: QualityParams | None = None) -> list[str]:
    """需要現金流量表的股票：任一換股日通過 月營收＋②＋③ 的股票。"""
    rp, qp = rp or RevenueParams(), qp or QualityParams()
    months = [ym for ym in available_months() if ym >= start_ym]
    codes: set[str] = set()
    sel_list = []
    with offline_mops():
        for ym in months:
            try:
                m, *_ = rs.screen_month(ym // 100, ym % 100, rp)
            except rs.ScreenerError:
                continue
            if not m.empty:
                sel_list.append((ym, m[[revenue_accelerating(r, qp.accel_months) for r in m.to_dict("records")]]))
    need = sorted({str(c).strip() for _, m in sel_list for c in m["代碼"]})
    panel = load_panel(codes=set(need))
    cal = panel["rc"].index
    for ym, m in sel_list:
        R = rebalance_date(ym, cal)
        if R is None:
            continue
        t = cal[cal.searchsorted(R) - 1]
        for c in m["代碼"]:
            c = str(c).strip()
            if c in panel["rc"].columns and ma_aligned(panel["rc"][c].loc[:t].dropna()).get("pass"):
                codes.add(c)
    return sorted(codes)


def main():
    ap = argparse.ArgumentParser(description="月營收選股／四條件選股回測")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="抓歷史月營收彙總表與候選股現金流量表（需網路，可中斷續抓）")
    f.add_argument("--start-year", type=int, default=2015, help="月營收從哪一年抓（回測 2019 起需往前 4 年）")
    f.add_argument("--no-ocf", action="store_true", help="不抓現金流量表（不測第 ④ 關）")
    r = sub.add_parser("run", help="離線回測")
    r.add_argument("--start", type=int, default=201901, help="第一個資料月份 yyyymm（預設 201901）")
    r.add_argument("--end", type=int, default=None)
    r.add_argument("--no-ocf", action="store_true", help="不測第 ④ 關")
    a = ap.parse_args()
    if a.cmd == "fetch":
        got = fetch_mops_history(a.start_year)
        print(f"月營收彙總表：{len(got)} 個月（{got[0] if got else '-'}～{got[-1] if got else '-'}）", flush=True)
        if not a.no_ocf:
            codes = candidate_codes()
            done, left = fetch_ocf_history(codes)
            print(f"現金流量表：本次抓 {done} 檔" + (f"，還差 {left} 檔（額度用完，稍後重跑 fetch）" if left else "，完成"))
        print("接著執行：python backtest_revenue.py run")
    else:
        s = run(a.start, a.end, use_ocf=not a.no_ocf)
        print_summary(s)
        print(f"\n結果：{OUT}")


if __name__ == "__main__":
    main()
