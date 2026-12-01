# backtest_weekly_kd.py
"""
「週KD低檔金叉」選股條件回測（源自 成功案例 南亞科 2021-10-27 買、12-02 賣）

用法（在專案資料夾）：
    .venv-mcp\\Scripts\\python backtest_weekly_kd.py            # 用 .cache/bt103/prices_yahoo/ 離線回測
結果：mcp_output/backtest_weekly_kd/（summary.csv、yearly.csv、trades.csv）

條件版本（全部只用訊號日收盤前已知的資料）：
  A 週KD低檔金叉      ：完整週線 K 由下往上穿越 D，且上一週 D < 30；訊號日＝該週最後交易日
  B A＋均線轉強        ：收盤 > MA20、MA5 > MA20、MA60 ≥ 5 日前的 MA60（季線止跌）
  C A＋多頭排列        ：MA5 > MA20 > MA60 且季線止跌（最嚴格、也最慢）
  D B＋底底高          ：近 20 日最低 > 前 20 日最低
  E A＋日KD高檔鈍化確認：金叉後 15 個交易日內，日 K ≥ 80 連續 3 天的那一天（每次金叉只算一次）
  F E＋均線轉強（B 的均線條件）
共同：20 日均量 ≥ 500 張。訊號日收盤後決定，隔日開盤買；開盤即漲停（≥ 昨收 × 1.095）視為買不到。

出場：
  持有20日／持有60日：固定天數，出場日收盤賣
  跌破月線          ：收盤 < MA20（還原價）→ 隔日開盤賣，最長 120 日
  週KD死叉          ：週線 K 向下穿越 D → 隔週第一天開盤賣，最長 120 日
報酬用還原價、扣來回成本 0.585%；基準＝同一買進日、全部（流動性合格）股票等權、同樣持有天數。
已知偏誤：股票池是目前仍掛牌的股票（存活者偏誤）；Yahoo 疑似錯價前後 60 日剔除。
"""
from __future__ import annotations

import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from backtest_103 import (COST, LIMIT_UP_OPEN, PRICES_YAHOO, _stats, adjusted_yahoo,  # noqa: E402
                          load_prices, yahoo_taint)
from indicators import tw_kd  # noqa: E402

OUT = ROOT / "mcp_output" / "backtest_weekly_kd"
LOW_D, DAY_HIGH, MIN_LOTS, CONFIRM_WIN, MAX_HOLD = 30.0, 80.0, 500.0, 15, 120
HOLDS = (20, 60)
VARIANTS = {"A": "A 週KD低檔金叉", "B": "B A＋均線轉強(季線止跌)", "C": "C A＋多頭排列",
            "D": "D B＋底底高", "E": "E A＋日KD高檔鈍化確認", "F": "F E＋均線轉強"}
EXITS = ["持有20日", "持有60日", "跌破月線", "週KD死叉"]


def _weekly(df: pd.DataFrame):
    wk = df.index.to_period("W-FRI")
    W = df.groupby(wk).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    last = pd.Series(np.arange(len(df)), index=df.index).groupby(wk).max()
    k, d = tw_kd(W["high"], W["low"], W["close"])
    k, d = k.to_numpy(), d.to_numpy()
    kp, dp = np.r_[np.nan, k[:-1]], np.r_[np.nan, d[:-1]]
    golden = (k > d) & (kp <= dp) & (dp < LOW_D)
    death = (k < d) & (kp >= dp)
    pos = last.to_numpy()
    return pos[golden], pos[death]


def _process(code: str):
    df = load_prices(code, PRICES_YAHOO)
    if df is None or len(df) < 150:
        return None
    df = df[~df.index.duplicated()]
    adj = adjusted_yahoo(df)
    n = len(df)
    c, lo, v = df["close"], df["low"], df["volume"]
    o_raw, c_raw = df["open"].to_numpy(), c.to_numpy()
    ma5, ma20, ma60 = c.rolling(5).mean(), c.rolling(20).mean(), c.rolling(60).mean()
    ma60_up = ma60 >= ma60.shift(5)
    trend = ((c > ma20) & (ma5 > ma20) & ma60_up).to_numpy()
    bull = ((ma5 > ma20) & (ma20 > ma60) & ma60_up).to_numpy()
    hl = (lo.rolling(20).min() > lo.shift(20).rolling(20).min()).to_numpy()
    liquid = (v.rolling(20).mean() / 1000 >= MIN_LOTS).to_numpy()
    taint = yahoo_taint(adj["close"])
    dk, _ = tw_kd(df["high"], df["low"], c)
    hot = (dk >= DAY_HIGH).to_numpy()
    run3 = hot & np.r_[False, hot[:-1]] & np.r_[False, False, hot[:-2]]

    gold, death = _weekly(df)
    ao, ac = adj["open"].to_numpy(), adj["close"].to_numpy()
    ama20 = adj["close"].rolling(20).mean().to_numpy()
    death_set = np.zeros(n, bool)
    death_set[death] = True

    sig = {k: [] for k in VARIANTS}
    for t in gold:
        if t < 80:
            continue
        sig["A"].append(t)
        if trend[t]:
            sig["B"].append(t)
            if hl[t]:
                sig["D"].append(t)
        if bull[t]:
            sig["C"].append(t)
        for u in range(t, min(t + CONFIRM_WIN + 1, n)):
            if run3[u]:
                sig["E"].append(u)
                if trend[u]:
                    sig["F"].append(u)
                break

    rows = []
    for var, ts in sig.items():
        for t in sorted(set(ts)):
            e = t + 1
            if e >= n or not liquid[t] or taint[t]:
                continue
            if o_raw[e] >= c_raw[t] * LIMIT_UP_OPEN:
                continue
            row = {"code": code, "variant": var, "signal_date": df.index[t].date(),
                   "entry_date": df.index[e].date(), "entry_raw": o_raw[e]}
            for H in HOLDS:
                x = e + H - 1
                row[f"持有{H}日"] = ac[x] / ao[e] - 1 - COST if x < n else np.nan
            # 跌破月線
            r = np.nan
            hd = np.nan
            for i in range(e, n):
                if i - e + 1 >= MAX_HOLD:
                    r, hd = ac[i] / ao[e] - 1 - COST, i - e + 1
                    break
                if ac[i] < ama20[i] and i + 1 < n:
                    r, hd = ao[i + 1] / ao[e] - 1 - COST, i + 1 - e
                    break
            row["跌破月線"], row["跌破月線_天數"] = r, hd
            r = hd = np.nan
            for i in range(e, n):
                if i - e + 1 >= MAX_HOLD:
                    r, hd = ac[i] / ao[e] - 1 - COST, i - e + 1
                    break
                if death_set[i] and i + 1 < n:
                    r, hd = ao[i + 1] / ao[e] - 1 - COST, i + 1 - e
                    break
            row["週KD死叉"], row["週KD死叉_天數"] = r, hd
            rows.append(row)

    # 基準：每個買進日、所有合格股票的固定持有報酬
    bench = {}
    ok = liquid & ~taint
    for H in HOLDS:
        e = np.arange(1, n - H + 1)
        t = e - 1
        m = ok[t]
        r = ac[e + H - 1] / ao[e] - 1 - COST
        s = pd.DataFrame({"d": df.index[e][m], "r": r[m]})
        bench[H] = s
    return rows, bench


def main():
    codes = sorted(p.name.split(".")[0] for p in PRICES_YAHOO.glob("*.csv.gz"))
    rows, bsum = [], {H: [] for H in HOLDS}
    with ProcessPoolExecutor(max_workers=os.cpu_count() or 2) as ex:
        for i, res in enumerate(ex.map(_process, codes, chunksize=20)):
            if res is None:
                continue
            rows += res[0]
            for H in HOLDS:
                bsum[H].append(res[1][H])
            if i % 300 == 0:
                print(f"{i}/{len(codes)}", flush=True)
    T = pd.DataFrame(rows)
    T["entry_date"] = pd.to_datetime(T["entry_date"])
    B = {H: pd.concat(bsum[H]).groupby("d")["r"].mean() for H in HOLDS}
    for H in HOLDS:
        T[f"基準{H}日"] = T["entry_date"].map(B[H])
    OUT.mkdir(parents=True, exist_ok=True)
    T.to_csv(OUT / "trades.csv", index=False, encoding="utf-8-sig")

    summ = []
    for var, label in VARIANTS.items():
        g = T[T.variant == var]
        for ex_ in EXITS:
            s = _stats(g[ex_].to_numpy(dtype=float))
            s = {"版本": label, "出場": ex_, **s}
            if ex_.startswith("持有"):
                H = int(ex_[2:-1])
                gg = g[[ex_, f"基準{H}日"]].dropna()
                s["基準平均(%)"] = round(gg[f"基準{H}日"].mean() * 100, 2)
                s["超額(%)"] = round((gg[ex_] - gg[f"基準{H}日"]).mean() * 100, 2)
                s["勝過基準(%)"] = round(((gg[ex_] > gg[f"基準{H}日"]).mean()) * 100, 1)
            else:
                s["平均持有天數"] = round(g[f"{ex_}_天數"].mean(), 1)
            summ.append(s)
    S = pd.DataFrame(summ)
    S.to_csv(OUT / "summary.csv", index=False, encoding="utf-8-sig")

    T["year"] = T["entry_date"].dt.year
    yr = []
    for (var, y), g in T.groupby(["variant", "year"]):
        gg = g[["持有60日", "基準60日"]].dropna()
        yr.append({"版本": var, "年": y, "筆數": len(g),
                   "持有60日平均(%)": round(g["持有60日"].mean() * 100, 2),
                   "持有60日勝率(%)": round((g["持有60日"] > 0).mean() * 100, 1),
                   "60日超額(%)": round((gg["持有60日"] - gg["基準60日"]).mean() * 100, 2) if len(gg) else None,
                   "跌破月線平均(%)": round(g["跌破月線"].mean() * 100, 2)})
    Y = pd.DataFrame(yr)
    Y.to_csv(OUT / "yearly.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(S.to_string(index=False))
    print(Y.pivot(index="年", columns="版本", values="60日超額(%)").to_string())
    print(T[(T.code == "2408") & (T.year == 2021)].to_string(index=False))


if __name__ == "__main__":
    main()
