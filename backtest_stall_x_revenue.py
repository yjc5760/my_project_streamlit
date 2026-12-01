# backtest_stall_x_revenue.py
"""
「KD 高檔鈍化後回檔買進」× 月營收選股 交集回測（離線，讀兩個既有回測的明細）

先跑過：backtest_kd_stall_pullback.py（trades.csv）、backtest_revenue.py run（picks.csv）
用法：.venv-mcp\\Scripts\\python backtest_stall_x_revenue.py
結果：mcp_output/backtest_stall_x_revenue/（summary.csv、trades.csv）

不偷看未來：鈍化回檔訊號日 t 只對照「換股日 ≤ t」最近一期公布的月營收名單（月營收次月 10 日前公告、11 日起換股）。
名單層級：
  月營收選股（全部入選，平均每月約 230 檔）／＋②營收不減速（約 25 檔）／月營收前20＋均量≥500張（回測驗證版）
  另測「近 3 期名單任一期有入選」（營收動能有延續性）。
對照組：月營收前20 本身在換股日開盤買、固定持有 20／60 日（backtest_revenue 的結果）。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
from backtest_103 import _stats  # noqa: E402

OUT = ROOT / "mcp_output" / "backtest_stall_x_revenue"
EXITS = ["持有20日", "持有60日", "停損前低＋週KD死叉", "停損回檔低＋週KD死叉", "停損前低＋停利前高"]
LISTS = {"月營收選股": "月營收選股", "營收不減速": "＋②營收不減速", "前20＋均量": "月營收前20＋均量≥500張"}


def main():
    T = pd.read_csv(ROOT / "mcp_output/backtest_kd_stall_pullback/trades.csv", dtype={"code": str},
                    parse_dates=["signal_date", "entry_date"])
    P = pd.read_csv(ROOT / "mcp_output/backtest_revenue/picks.csv", dtype={"代碼": str}, parse_dates=["換股日"])
    reb = pd.DatetimeIndex(sorted(P["換股日"].unique()))
    T = T[(T.signal_date >= reb[0])].copy()
    k = reb.searchsorted(pd.DatetimeIndex(T.signal_date), side="right") - 1      # 最近一期（換股日 ≤ t）
    T["期"] = k
    period = {d: i for i, d in enumerate(reb)}
    P["期"] = P["換股日"].map(period)
    for name, col in LISTS.items():
        s = set(zip(P.loc[P[col], "期"], P.loc[P[col], "代碼"]))
        T[name] = [(p, c) in s for p, c in zip(T["期"], T["code"])]
        T[name + "(近3期)"] = [any((p - j, c) in s for j in range(3)) for p, c in zip(T["期"], T["code"])]

    wk = T["週K向上"].astype(bool)
    groups = {"鈍化回檔 全部": T, "鈍化回檔＋週K向上": T[wk]}
    for name in LISTS:
        groups[f"∩ {name}"] = T[T[name]]
        groups[f"∩ {name}＋週K向上"] = T[T[name] & wk]
        groups[f"∩ {name}(近3期)"] = T[T[name + "(近3期)"]]
    groups["∩ 前20＋均量＋第3次以上"] = T[T["前20＋均量(近3期)"] & (T["第幾次"] >= 3)]

    rows = []
    for g_name, g in groups.items():
        for ex in EXITS:
            s = _stats(g[ex].to_numpy(dtype=float))
            gg = g[[ex, "基準_" + ex]].dropna()
            rows.append({"組別": g_name, "出場": ex, **s, "平均持有天數": round(g[ex + "_天數"].mean(), 1),
                         "超額(%)": round((gg[ex] - gg["基準_" + ex]).mean() * 100, 2),
                         "勝過基準(%)": round((gg[ex] > gg["基準_" + ex]).mean() * 100, 1),
                         "涵蓋月數": int(g["期"].nunique())})
    # 對照：月營收前20 換股日買進固定持有
    R = P[P["月營收前20＋均量≥500張"]]
    for H in (20, 60):
        r = R[f"持有{H}日(%)"].dropna() / 100
        b = R.loc[r.index, f"基準{H}日(%)"] / 100
        rows.append({"組別": "對照：月營收前20＋均量（換股日買）", "出場": f"持有{H}日", **_stats(r.to_numpy()),
                     "平均持有天數": H, "超額(%)": round((r - b).mean() * 100, 2),
                     "勝過基準(%)": round((r > b).mean() * 100, 1), "涵蓋月數": int(R["期"].nunique())})
    S = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    S.to_csv(OUT / "summary.csv", index=False, encoding="utf-8-sig")
    T.to_csv(OUT / "trades.csv", index=False, encoding="utf-8-sig")

    # 同一批前20股票：用鈍化回檔擇時 vs 換股日直接買（同一檔、同一期）
    m = T[T["前20＋均量"]].merge(R[["期", "代碼", "持有60日(%)", "基準60日(%)"]],
                               left_on=["期", "code"], right_on=["期", "代碼"], how="left")
    pd.set_option("display.width", 300)
    pd.set_option("display.max_columns", 30)
    cols = ["組別", "出場", "筆數", "勝率(%)", "平均(%)", "中位數(%)", "獲利因子", "平均持有天數", "超額(%)", "勝過基準(%)", "涵蓋月數"]
    print(S[cols].to_string(index=False))
    mm = m.dropna(subset=["持有60日", "持有60日(%)"])
    print(f"\n同股同期比較（前20名單內有鈍化回檔訊號者，{len(mm)} 筆）："
          f"擇時進場 60日平均 {mm['持有60日'].mean()*100:.2f}% vs 換股日買 60日平均 {mm['持有60日(%)'].mean():.2f}%")
    T["year"] = T.signal_date.dt.year
    g = T[T["前20＋均量(近3期)"]]
    print(g.groupby("year").apply(lambda x: pd.Series({
        "筆數": len(x), "60日平均": x["持有60日"].mean() * 100,
        "60日超額": (x["持有60日"] - x["基準_持有60日"]).mean() * 100,
        "死叉超額": (x["停損前低＋週KD死叉"] - x["基準_停損前低＋週KD死叉"]).mean() * 100}),
        include_groups=False).round(2).to_string())


if __name__ == "__main__":
    main()
