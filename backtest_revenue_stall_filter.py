# backtest_revenue_stall_filter.py
"""
月營收前20＋均量 在換股日用「日KD鈍化／週K」當濾網（換股日開盤買，固定持有 20／60 日；報酬取自 backtest_revenue 的 picks.csv）
濾網只用換股日前一個交易日收盤以前的資料。
用法：.venv-mcp\\Scripts\\python backtest_revenue_stall_filter.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from backtest_103 import PRICES_YAHOO, _stats, load_prices, weekly_k_asof  # noqa: E402
from backtest_kd_stall_pullback import GAP, HOT, _episodes  # noqa: E402
from indicators import poc_condition, rolling_volume_profile, tw_kd  # noqa: E402

POC_N, POC_TOL = 125, 3.0                                    # 和選股103 第 9 條件相同

OUT = ROOT / "mcp_output" / "backtest_stall_x_revenue"


def stair_i(close: pd.Series) -> np.ndarray:
    """I 值（階梯訊號），和 stock_analyzer._calculate_stair_signal 相同。"""
    s5, s20, s60 = (close.rolling(n).mean().to_numpy() for n in (5, 20, 60))
    a, b, c = (s5 - s20) / s20 * 100, (s20 - s60) / s60 * 100, (s5 - s60) / s60 * 100
    sig = np.where((a >= c) & (c >= b), 1, np.where((c >= a) & (a >= b), 2, np.where((c >= b) & (b >= a), 3,
          np.where((b >= c) & (c >= a), -1, np.where((b >= a) & (a >= c), -2, -3))))).astype(float)
    sig[(np.abs(a - b) < 0.1) & (np.abs(b - c) < 0.1)] = 0
    sig[np.isnan(a) | np.isnan(b) | np.isnan(c)] = np.nan
    return sig


def feats(code, dates):
    df = load_prices(code, PRICES_YAHOO)
    if df is None:
        return {}
    df = df[~df.index.duplicated()]
    dk, _ = tw_kd(df["high"], df["low"], df["close"])
    dk = dk.to_numpy()
    wk, wkp = weekly_k_asof(df)
    eps = _episodes(dk >= HOT)
    iv = stair_i(df["close"])
    poc, val, vah = rolling_volume_profile(df["high"], df["low"], df["volume"], POC_N, 1.0, 70.0)
    cl = df["close"].to_numpy(dtype=float)
    c9 = poc_condition(cl, poc, vah, POC_TOL, True)
    out = {}
    for R in dates:
        t = df.index.searchsorted(R) - 1                     # 換股日前一個交易日
        if t < 60:
            continue
        past = [(s, z) for s, z in eps if z <= t]
        recent = [e for e in past if e[1] >= t - 60]
        # 連續鈍化次數（相隔 < GAP 視為同一段）
        nth = 0
        prev = None
        for s, z in past:
            nth = nth + 1 if prev is not None and s - prev < GAP else 1
            prev = z
        if not past or past[-1][1] < t - GAP:
            nth = 0
        out[R] = {"近60日有鈍化": bool(recent), "鈍化次數": nth, "現在鈍化中": bool(dk[t] >= HOT and dk[t - 1] >= HOT and dk[t - 2] >= HOT),
                  "週K向上": bool(wk[t] > wkp[t]), "日K": dk[t], "I值": iv[t],
                  "POC條件": bool(c9[t]), "距POC(%)": (cl[t] / poc[t] - 1) * 100,
                  "POC位置": ("價值區上方" if cl[t] > vah[t] else "POC～VAH" if cl[t] >= poc[t]
                            else "VAL～POC" if cl[t] >= val[t] else "價值區下方")}
    return out


def main():
    P = pd.read_csv(ROOT / "mcp_output/backtest_revenue/picks.csv", dtype={"代碼": str}, parse_dates=["換股日"])
    R = P[P["月營收前20＋均量≥500張"]].copy()
    F = {}
    for code, g in R.groupby("代碼"):
        for d, v in feats(code, g["換股日"].unique()).items():
            F[(code, d)] = v
    X = pd.DataFrame([{**v, "代碼": c, "換股日": d} for (c, d), v in F.items()])
    R = R.merge(X, on=["代碼", "換股日"], how="left")
    groups = {"前20＋均量 全部": R,
              "近60日有鈍化": R[R["近60日有鈍化"] == True], "近60日沒鈍化": R[R["近60日有鈍化"] == False],
              "鈍化次數≥3": R[R["鈍化次數"] >= 3], "鈍化次數1-2": R[R["鈍化次數"].between(1, 2)],
              "現在鈍化中": R[R["現在鈍化中"] == True],
              "週K向上": R[R["週K向上"] == True], "週K向下": R[R["週K向上"] == False],
              "近60日有鈍化＋週K向上": R[(R["近60日有鈍化"] == True) & (R["週K向上"] == True)]}
    for v in (3, 2, 1, 0, -1, -2, -3):
        groups[f"I={v}"] = R[R["I值"] == v]
    groups["I>0"] = R[R["I值"] > 0]
    groups["I≤0"] = R[R["I值"] <= 0]
    groups["I∈{2,3}"] = R[R["I值"].isin([2, 3])]
    best = (R["近60日有鈍化"] == True) & (R["週K向上"] == True)
    groups["鈍化＋週K向上＋I>0"] = R[best & (R["I值"] > 0)]
    groups["鈍化＋週K向上＋I=1"] = R[best & (R["I值"] == 1)]
    groups["鈍化＋週K向上＋I∈{2,3}"] = R[best & R["I值"].isin([2, 3])]
    groups["鈍化＋週K向上＋I≤0"] = R[best & (R["I值"] <= 0)]
    groups["週K向上＋I>0"] = R[(R["週K向上"] == True) & (R["I值"] > 0)]
    for pos in ("價值區上方", "POC～VAH", "VAL～POC", "價值區下方"):
        groups[f"POC位置={pos}"] = R[R["POC位置"] == pos]
    groups["POC條件(103第9條)"] = R[R["POC條件"] == True]
    groups["非POC條件"] = R[R["POC條件"] == False]
    b23 = best & R["I值"].isin([2, 3])
    groups["鈍化＋週K↑＋I∈{2,3}＋POC條件"] = R[b23 & (R["POC條件"] == True)]
    groups["鈍化＋週K↑＋I∈{2,3}＋非POC條件"] = R[b23 & (R["POC條件"] == False)]
    groups["鈍化＋週K↑＋I∈{2,3}＋價值區上方"] = R[b23 & (R["POC位置"] == "價值區上方")]
    groups["鈍化＋週K↑＋I∈{2,3}＋在POC之上"] = R[b23 & (R["距POC(%)"] >= 0)]
    groups["週K↑＋I>0＋POC條件"] = R[(R["週K向上"] == True) & (R["I值"] > 0) & (R["POC條件"] == True)]
    groups["週K↑＋I>0＋價值區上方"] = R[(R["週K向上"] == True) & (R["I值"] > 0) & (R["POC位置"] == "價值區上方")]
    rows = []
    for name, g in groups.items():
        for H in (20, 60):
            r = g[f"持有{H}日(%)"].dropna() / 100
            b = g.loc[r.index, f"基準{H}日(%)"] / 100
            rows.append({"組別": name, "持有": f"{H}日", **_stats(r.to_numpy()),
                         "超額(%)": round((r - b).mean() * 100, 2), "勝過基準(%)": round((r > b).mean() * 100, 1),
                         "每期平均檔數": round(len(g) / R["資料月份"].nunique(), 1)})
    S = pd.DataFrame(rows)
    S.to_csv(OUT / "revenue_stall_filter.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 300)
    pd.set_option("display.max_columns", 30)
    print(S[["組別", "持有", "筆數", "勝率(%)", "平均(%)", "中位數(%)", "獲利因子", "超額(%)", "勝過基準(%)", "每期平均檔數"]].to_string(index=False))
    R["year"] = R["換股日"].dt.year
    R["組"] = np.where(best & (R["I值"] > 0), "鈍化＋週K↑＋I>0", np.where(best, "鈍化＋週K↑", "其他"))
    print(R.groupby(["year", "組"]).apply(lambda g: (g["持有60日(%)"] - g["基準60日(%)"]).mean(), include_groups=False).unstack().round(2).to_string())
    print(R.groupby(["year", "組"]).size().unstack().to_string())
    print(R.groupby(["year", "近60日有鈍化"]).apply(lambda g: (g["持有60日(%)"] - g["基準60日(%)"]).mean(), include_groups=False).unstack().round(2).to_string())


if __name__ == "__main__":
    main()
