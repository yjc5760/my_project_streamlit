# backtest_momentum_score.py
"""
月營收選股 ×「動能分數」排序：月調倉投組回測（和 backtest_revenue.exit_study 同一個模擬器、同一段期間、同一個基準）

先跑過 backtest_revenue.py run（monthly.csv、picks.csv）。
用法：.venv-mcp\\Scripts\\python backtest_momentum_score.py
結果：mcp_output/backtest_momentum_score/（summary.csv、yearly.csv、curves.csv、cohorts.csv）

動能分數：momentum_score.momentum_features（和選股頁同一個函式；只用換股日以前的日線，0～4 分）
  ① 近 60 日出現過日 KD 高檔鈍化  ② 週 K 向上  ③ I 值 = 2 或 3  ④ 收盤在 125 日價值區上緣（VAH）之上
候選池：可交易、20 日均量 ≥ 500 張、依「最弱月超越前高」排名的前 20（現行）或前 40。
同分時依「最弱月超越前高」排名。分數門檻版：檔數不固定，沒有入選就空手。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest_revenue as br  # noqa: E402
import backtest_103 as bt  # noqa: E402
from momentum_score import FLAGS, MOM_TOP_N, momentum_features  # noqa: E402


def feats(code: str, dates) -> dict:
    df = bt.load_prices(code, bt.PRICES_YAHOO)
    if df is None:
        return {}
    df = df[~df.index.duplicated()]
    return {pd.Timestamp(d): momentum_features(df, pd.Timestamp(d)) for d in dates}

OUT = ROOT / "mcp_output" / "backtest_momentum_score"
SRC = ROOT / "mcp_output" / "backtest_revenue"


def main():
    M = pd.read_csv(SRC / "monthly.csv")
    P = pd.read_csv(SRC / "picks.csv", dtype={"代碼": str}, parse_dates=["換股日"])
    months = list(M["資料月份"])
    Rs = [pd.Timestamp(x) for x in M["換股日"]]
    bench = (M["基準報酬(%)"] / 100).iloc[:-1].reset_index(drop=True)

    # 候選池：每月前 40（可交易＋均量）
    pools = {}
    for ym in months:
        g = P[(P["資料月份"] == ym) & P["可交易"] & (P["均量20(張)"] >= br.MIN_VOL_LOTS)]
        pools[ym] = g.sort_values("最弱月超越前高(%)", ascending=False).head(40)
    allc = pd.concat(pools.values())
    F = {}
    for code, g in allc.groupby("代碼"):
        for d, v in feats(code, g["換股日"].unique()).items():
            F[(code, pd.Timestamp(d))] = v
    rows = []
    for ym in months:
        g = pools[ym].reset_index(drop=True)
        for rank, r in g.iterrows():
            f = F.get((r["代碼"], r["換股日"]), {})
            sc = {k: bool(f.get(k)) for k in FLAGS}
            rows.append({"資料月份": ym, "代碼": r["代碼"], "名稱": r["名稱"], "排名": rank + 1,
                         "I值": f.get("I值"), **sc, "分數": sum(sc.values())})
    C = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    C.to_csv(OUT / "cohorts.csv", index=False, encoding="utf-8-sig")

    def pick(fn):
        return [fn(C[C["資料月份"] == ym]) for ym in months]

    top = lambda pool, n: (lambda g: list(g[g["排名"] <= pool].sort_values(["分數", "排名"], ascending=[False, True]).head(n)["代碼"]))
    thr = lambda pool, s: (lambda g: list(g[(g["排名"] <= pool) & (g["分數"] >= s)]["代碼"]))
    cond = lambda pool, m: (lambda g: list(g[(g["排名"] <= pool) & m(g)]["代碼"]))
    variants = {
        "現行：前20": pick(lambda g: list(g[g["排名"] <= 20]["代碼"])),
        "前20 依分數取10": pick(top(20, 10)),
        f"前20 依分數取{MOM_TOP_N}": pick(top(20, MOM_TOP_N)),
        "前20 依分數取5": pick(top(20, 5)),
        "前20 分數≥2": pick(thr(20, 2)),
        "前20 分數≥3": pick(thr(20, 3)),
        "前20 剔除0～1分": pick(thr(20, 2)),
        "前20 只要突破價值區": pick(cond(20, lambda g: g["突破價值區"])),
        "前40 依分數取20": pick(top(40, 20)),
        "前40 依分數取10": pick(top(40, 10)),
        "前40 分數≥3": pick(thr(40, 3)),
    }
    del variants["前20 剔除0～1分"]
    panel = br.load_panel(codes=set(C["代碼"]))
    res, curves, yearly = {}, {}, {}
    for name, coh in variants.items():
        d = br.simulate_positions(panel, Rs, coh, 1, None)
        s = br._variant_stats(d, bench)
        s["空手月數"] = int((d["部位數"].iloc[br.WARMUP:] == 0).sum())
        dd = d.iloc[br.WARMUP:].reset_index(drop=True)
        bb = bench.iloc[br.WARMUP:br.WARMUP + len(dd)].reset_index(drop=True)
        yr = pd.to_datetime(dd["換股日"]).dt.year
        yearly[name] = pd.DataFrame({"r": dd["淨報酬"], "b": bb, "y": yr}).groupby("y")[["r", "b"]].apply(
            lambda g: ((1 + g["r"]).prod() - (1 + g["b"]).prod()) * 100).round(1)
        # 前後兩半
        h = len(dd) // 2
        for lab, sl in (("前半", slice(0, h)), ("後半", slice(h, None))):
            r, b = dd["淨報酬"].iloc[sl], bb.iloc[sl]
            yrs = len(r) / 12
            s[f"{lab}年化超額"] = round(br._ann(r, yrs) - br._ann(b, yrs), 1)
        res[name] = s
        curves[name] = d["淨報酬"].to_numpy()
    S = pd.DataFrame(res).T
    S.index.name = "版本"
    S.to_csv(OUT / "summary.csv", encoding="utf-8-sig")
    import json
    with open(OUT / "summary.json", "w", encoding="utf-8") as fh:
        json.dump({"期間": [str(Rs[br.WARMUP].date()), str(Rs[-1].date())], "換股次數": len(Rs) - 1 - br.WARMUP,
                   "選股": f"月營收前20＋均量≥{int(br.MIN_VOL_LOTS)}張，依動能分數取 {MOM_TOP_N} 檔（同分依最弱月超越前高）",
                   "說明": "每月換股、等權；成本 買 0.1425%、賣 0.4425%；基準＝全市場等權；去掉前 2 期暖機（和持有期與出場同一段）",
                   "結果": {k: {kk: (vv.item() if hasattr(vv, "item") else vv) for kk, vv in v.items()} for k, v in res.items()}},
                  fh, ensure_ascii=False, indent=1, default=str)
    Y = pd.DataFrame(yearly)
    Y.to_csv(OUT / "yearly.csv", encoding="utf-8-sig")
    pd.DataFrame({"換股日": Rs[:-1], "基準": bench.to_numpy(), **curves}).to_csv(OUT / "curves.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 300)
    pd.set_option("display.max_columns", 30)
    print(f"期間 {Rs[br.WARMUP].date()} ～ {Rs[-1].date()}")
    print(S[["年化報酬(%)", "基準年化(%)", "年化超額(百分點)", "月超額t值", "正超額年數", "最大回撤(%)(月資料)",
             "月報酬波動(%)", "平均部位數", "空手月數", "平均月換手(%)", "年成本(%)", "2022年報酬(%)", "前半年化超額", "後半年化超額"]].to_string())
    print("\n逐年超額（百分點）")
    print(Y.T.to_string())
    print("\n分數分布（前20）", C[C["排名"] <= 20]["分數"].value_counts().sort_index().to_dict())


if __name__ == "__main__":
    main()
