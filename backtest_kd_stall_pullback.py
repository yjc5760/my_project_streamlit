# backtest_kd_stall_pullback.py
"""
「KD 高檔鈍化後回檔買進」回測（源自 KD鈍化操作學.pdf、高檔鈍化後回檔買進.pdf）

用法：.venv-mcp\\Scripts\\python backtest_kd_stall_pullback.py
結果：mcp_output/backtest_kd_stall_pullback/（summary.csv、trades.csv）

規則（只用訊號日收盤前已知的資料；訊號用原始價、報酬用還原價）：
  鈍化  ：日 K ≥ 80 連續 ≥ 3 天的一段。第幾次＝與前一段鈍化相隔 < 60 個交易日就累加，否則重新算第 1 次
  前低 L：鈍化開始前 20 日的最低價；前高 H：鈍化開始到訊號日的最高價
  進場  ：鈍化結束（K < 80）後 20 日內，第一次日 KD 黃金交叉，且這段回檔最低價始終 > L → 隔日開盤買
          （開盤即漲停視為買不到；20 日均量 ≥ 500 張）
  濾網  ：週K向上（當週即時週 K > 上週 K）、18MA > 50MA，分組比較
出場：
  停損前低＋停利前高 ：收盤 < L → 隔日開盤賣；盤中碰到 H → 以 H（或跳空開盤價）賣；最長 60 日
  停損前低＋週KD死叉 ：收盤 < L → 隔日開盤賣；週 KD 死叉 → 下週第一天開盤賣；最長 120 日
  停損回檔低＋週KD死叉：同上，但停損改用鈍化結束後到訊號日的回檔最低價 P
  持有20日／持有60日 ：固定天數、無停損
基準：全市場（流動性合格）等權指數，同一段持有期間的報酬（扣同樣成本）。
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
                          load_prices, weekly_k_asof, yahoo_taint)
from backtest_weekly_kd import _weekly  # noqa: E402
from indicators import tw_kd  # noqa: E402

OUT = ROOT / "mcp_output" / "backtest_kd_stall_pullback"
HOT, RUN, GAP, PRE, WIN, MIN_LOTS = 80.0, 3, 60, 20, 20, 500.0
EXITS = {"停損前低＋停利前高": 60, "停損前低＋週KD死叉": 120, "停損回檔低＋週KD死叉": 120, "持有20日": 20, "持有60日": 60}


def _episodes(hot: np.ndarray):
    eps, i, n = [], 0, len(hot)
    while i < n:
        if hot[i]:
            j = i
            while j + 1 < n and hot[j + 1]:
                j += 1
            if j - i + 1 >= RUN:
                eps.append((i, j))
            i = j + 1
        else:
            i += 1
    return eps


def _process(code: str):
    df = load_prices(code, PRICES_YAHOO)
    if df is None or len(df) < 150:
        return None
    df = df[~df.index.duplicated()]
    adj = adjusted_yahoo(df)
    n = len(df)
    o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    ao, ac = adj["open"].to_numpy(), adj["close"].to_numpy()
    f = ac / c                                                   # 還原係數
    cs = df["close"]
    ma18, ma50 = cs.rolling(18).mean().to_numpy(), cs.rolling(50).mean().to_numpy()
    liquid = (df["volume"].rolling(20).mean() / 1000 >= MIN_LOTS).to_numpy()
    taint = yahoo_taint(adj["close"])
    dk, dd = (x.to_numpy() for x in tw_kd(df["high"], df["low"], cs))
    wk, wk_prev = weekly_k_asof(df)
    _, death = _weekly(df)
    dset = np.zeros(n, bool)
    dset[death] = True

    rows, prev_end, nth = [], -10**9, 0
    for s, z in _episodes(dk >= HOT):
        nth = nth + 1 if s - prev_end < GAP else 1
        prev_end = z
        if s < 60:
            continue
        L = l[s - PRE:s].min()
        lowest, t = np.inf, None
        for u in range(z + 1, min(z + 1 + WIN, n)):
            lowest = min(lowest, l[u])
            if lowest <= L or dk[u] >= HOT:                      # 破前低（轉浪）或再度鈍化 → 這次不算
                break
            if dk[u] > dd[u] and dk[u - 1] <= dd[u - 1]:
                t = u
                break
        if t is None:
            continue
        e = t + 1
        if e >= n or not liquid[t] or taint[t] or o[e] >= c[t] * LIMIT_UP_OPEN:
            continue
        H = h[s:t + 1].max()
        P = l[z + 1:t + 1].min()                                 # 回檔低點
        row = {"code": code, "signal_date": df.index[t].date(), "entry_date": df.index[e].date(),
               "第幾次": nth, "週K向上": bool(wk[t] > wk_prev[t]), "18MA>50MA": bool(ma18[t] > ma50[t]),
               "進場價": o[e], "前低": L, "前高": H,
               "停損距離(%)": (L / o[e] - 1) * 100, "回檔低距離(%)": (P / o[e] - 1) * 100, "目標距離(%)": (H / o[e] - 1) * 100}
        seg = slice(e, min(e + 60, n))
        hit_h = np.nonzero(h[seg] >= H)[0]
        hit_l = np.nonzero(c[seg] < L)[0]
        row["60日內創前高"] = bool(len(hit_h)) and (not len(hit_l) or hit_h[0] <= hit_l[0])
        row["60日內先破前低"] = bool(len(hit_l)) and (not len(hit_h) or hit_l[0] < hit_h[0])
        for name, mx in EXITS.items():
            r = x = None
            for i in range(e, n):
                last = i - e + 1 >= mx
                if name.startswith("持有"):
                    if last:
                        r, x = ac[i] / ao[e] - 1 - COST, i
                        break
                    continue
                if name == "停損前低＋停利前高" and h[i] >= H:
                    px = max(o[i], H) if i > e else max(o[e], H)
                    r, x = px * f[i] / ao[e] - 1 - COST, i
                    break
                stop = P if name.startswith("停損回檔低") else L
                if (c[i] < stop or (name.endswith("週KD死叉") and dset[i])) and i + 1 < n:
                    r, x = ao[i + 1] / ao[e] - 1 - COST, i + 1
                    break
                if last:
                    r, x = ac[i] / ao[e] - 1 - COST, i
                    break
            row[name] = np.nan if r is None else r
            row[name + "_天數"] = np.nan if x is None else x - e + 1
            row[name + "_出場日"] = None if x is None else df.index[x].date()
        rows.append(row)

    rr = pd.Series(ac).pct_change().to_numpy()
    m = np.r_[False, liquid[:-1]] & ~taint
    idx = pd.DataFrame({"d": df.index[m], "r": rr[m]})
    return rows, idx


def main():
    codes = sorted(p.name.split(".")[0] for p in PRICES_YAHOO.glob("*.csv.gz"))
    rows, idx = [], []
    with ProcessPoolExecutor(max_workers=os.cpu_count() or 2) as ex:
        for i, res in enumerate(ex.map(_process, codes, chunksize=20)):
            if res:
                rows += res[0]
                idx.append(res[1])
            if i % 400 == 0:
                print(f"{i}/{len(codes)}", flush=True)
    T = pd.DataFrame(rows)
    I = (1 + pd.concat(idx).groupby("d")["r"].mean().fillna(0)).cumprod()
    for col in ("entry_date",):
        T[col] = pd.to_datetime(T[col])
    pos = {d: k for k, d in enumerate(I.index)}
    Iv = I.to_numpy()
    for name in EXITS:
        b = []
        for ed, xd in zip(T["entry_date"], T[name + "_出場日"]):
            if xd is None or pd.isna(xd) or ed not in pos or pd.Timestamp(xd) not in pos:
                b.append(np.nan)
                continue
            b.append(Iv[pos[pd.Timestamp(xd)]] / Iv[pos[ed] - 1] - 1 - COST)
        T["基準_" + name] = b
    OUT.mkdir(parents=True, exist_ok=True)
    T.to_csv(OUT / "trades.csv", index=False, encoding="utf-8-sig")

    T["次數組"] = T["第幾次"].clip(upper=3).map({1: "第1次", 2: "第2次", 3: "第3次以上"})
    groups = {"全部": T,
              "第1次": T[T.次數組 == "第1次"], "第2次": T[T.次數組 == "第2次"], "第3次以上": T[T.次數組 == "第3次以上"],
              "週K向上": T[T.週K向上], "週K向下": T[~T.週K向上],
              "18MA>50MA": T[T["18MA>50MA"]], "18MA<=50MA": T[~T["18MA>50MA"]],
              "第1次＋週K向上": T[(T.次數組 == "第1次") & T.週K向上],
              "第1次＋週K向上＋18>50": T[(T.次數組 == "第1次") & T.週K向上 & T["18MA>50MA"]],
              "全條件(週K向上＋18>50)": T[T.週K向上 & T["18MA>50MA"]]}
    out = []
    for gname, g in groups.items():
        for name in EXITS:
            s = _stats(g[name].to_numpy(dtype=float))
            gg = g[[name, "基準_" + name]].dropna()
            out.append({"組別": gname, "出場": name, **s,
                        "平均持有天數": round(g[name + "_天數"].mean(), 1),
                        "超額(%)": round((gg[name] - gg["基準_" + name]).mean() * 100, 2),
                        "勝過基準(%)": round((gg[name] > gg["基準_" + name]).mean() * 100, 1),
                        "60日內創前高(%)": round(g["60日內創前高"].mean() * 100, 1),
                        "先破前低(%)": round(g["60日內先破前低"].mean() * 100, 1)})
    S = pd.DataFrame(out)
    S.to_csv(OUT / "summary.csv", index=False, encoding="utf-8-sig")
    T["year"] = T["entry_date"].dt.year
    Y = T.groupby("year")[T.columns.drop("year")].apply(lambda g: pd.Series({
        "筆數": len(g), "停利前高平均(%)": g["停損前低＋停利前高"].mean() * 100,
        "超額(%)": (g["停損前低＋停利前高"] - g["基準_停損前低＋停利前高"]).mean() * 100,
        "週KD死叉超額(%)": (g["停損前低＋週KD死叉"] - g["基準_停損前低＋週KD死叉"]).mean() * 100,
        "回檔低＋死叉超額(%)": (g["停損回檔低＋週KD死叉"] - g["基準_停損回檔低＋週KD死叉"]).mean() * 100}))
    Y.round(2).to_csv(OUT / "yearly.csv", encoding="utf-8-sig")
    pd.set_option("display.width", 300)
    pd.set_option("display.max_columns", 30)
    cols = ["組別", "出場", "筆數", "勝率(%)", "平均(%)", "中位數(%)", "獲利因子", "平均持有天數", "超額(%)",
            "勝過基準(%)", "60日內創前高(%)", "先破前低(%)"]
    print(S[cols].to_string(index=False))
    print(Y.round(2).to_string())
    print(T[["停損距離(%)", "回檔低距離(%)", "目標距離(%)"]].describe().round(2).to_string())
    print(T[T.code.isin(["2408", "2474"])][["code", "signal_date", "第幾次", "週K向上", "18MA>50MA",
          "停損前低＋停利前高", "停損前低＋停利前高_天數"]].tail(12).to_string(index=False))


if __name__ == "__main__":
    main()
