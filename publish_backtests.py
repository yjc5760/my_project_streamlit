# publish_backtests.py
"""
把 Streamlit Cloud 需要、但只有本機能產生的資料放進版控：
  1. 回測結果（「回測結果」頁面用）
  2. 月營收快照 data/mops_revenue/<年>.csv.gz（選股用；雲端主機常連不上公開資訊觀測站）

    .venv-mcp\\Scripts\\python publish_backtests.py                # 兩者都做
    .venv-mcp\\Scripts\\python publish_backtests.py --revenue-only # 只更新月營收快照（每月 13 日後跑一次）

mcp_output/（不進版控）→ backtest_results/（進版控），只複製頁面要讀的檔案，CSV 壓成 .csv.gz：
  - backtest_103/<版本>/：summary.json、trades.csv、market_index.csv
  - backtest_revenue/   ：summary.json、monthly.csv、picks.csv
  - backtest_momentum_score/：summary.json、summary.csv、yearly.csv、curves.csv（先跑 backtest_momentum_score.py）
每次執行會先清掉 backtest_results/ 裡對應的舊檔，再整份重寫。

月營收快照：2016 年起（側邊欄最多比較過去 10 年）到最新「應已公告」的月份。
來源優先用 backtest_revenue.py fetch 的本機快取 .cache/bt_rev/mops/（檔案時間須在該月應公告日之後），
沒有才即時抓 MOPS；最近 3 個月每次都重新確認。內容沒變的年份不會重寫。

執行完記得 commit backtest_results/ 與 data/mops_revenue/ 再 push。
"""
from __future__ import annotations

import argparse
import gzip
import shutil
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "mcp_output"
DST = ROOT / "backtest_results"

JOBS = {  # 子資料夾: (是否有多個版本, 要複製的 CSV)
    "backtest_103": (True, ("trades", "market_index")),
    "backtest_revenue": (False, ("monthly", "picks")),
    "backtest_momentum_score": (False, ("summary", "yearly", "curves")),
}


def _copy_run(src: Path, dst: Path, csvs: tuple[str, ...]) -> int:
    dst.mkdir(parents=True, exist_ok=True)
    for old in dst.iterdir():
        if old.is_file():
            old.unlink()
    shutil.copy2(src / "summary.json", dst / "summary.json")
    total = (dst / "summary.json").stat().st_size
    for name in csvs:
        f = src / f"{name}.csv"
        if not f.exists():
            continue
        out = dst / f"{name}.csv.gz"
        with open(f, "rb") as fi, gzip.GzipFile(out, "wb", mtime=0) as fo:   # mtime=0：內容沒變就不產生 git 差異
            shutil.copyfileobj(fi, fo)
        total += out.stat().st_size
    return total


REV_START_YEAR = 2016
REV_COLS = ["code", "name", "revenue", "rev_prev_month", "rev_last_year", "mom", "yoy", "market", "ym"]
BT_CACHE = ROOT / ".cache" / "bt_rev" / "mops"


def _month_df(ym: int, refresh: bool, existing: pd.DataFrame | None) -> pd.DataFrame | None:
    import revenue_screener as rs
    y, m = divmod(ym, 100)
    if existing is not None and not refresh:
        return existing
    pkl = BT_CACHE / f"{ym}.pkl"
    if pkl.exists() and rs.should_be_published(y, m, date.fromtimestamp(pkl.stat().st_mtime)):
        df = pd.read_pickle(pkl)
        if not df.empty:
            return df
    try:
        df = rs.fetch_mops_month_live(y, m)
    except rs.ScreenerError as e:
        print(f"  {y}/{m:02d}：MOPS 抓取失敗，沿用快照舊資料（{e}）" if existing is not None
              else f"  {y}/{m:02d}：MOPS 抓取失敗，快照缺這個月（{e}）")
        return existing
    return df if not df.empty else existing


def publish_revenue(start_year: int = REV_START_YEAR) -> int:
    import revenue_screener as rs
    today = date.today()
    latest = today.year * 100 + today.month
    while not rs.should_be_published(latest // 100, latest % 100, today):
        latest = rs._shift(latest, -1)
    refresh_from = rs._shift(latest, -2)
    out_dir = rs.SNAPSHOT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    n_written = 0
    for year in range(start_year, latest // 100 + 1):
        f = out_dir / f"{year}.csv.gz"
        old = pd.read_csv(f, dtype={"code": str, "name": str, "market": str}) if f.exists() else pd.DataFrame()
        old_by = {int(k): g for k, g in old.groupby("ym")} if len(old) else {}
        frames = []
        for m in range(1, 13):
            ym = year * 100 + m
            if ym > latest:
                break
            df = _month_df(ym, ym >= refresh_from, old_by.get(ym))
            if df is not None and not df.empty:
                frames.append(df.assign(ym=ym)[REV_COLS])
        if not frames:
            print(f"  {year}：沒有資料")
            continue
        new = pd.concat(frames, ignore_index=True)
        text = new.to_csv(index=False)
        if f.exists() and old[REV_COLS].to_csv(index=False) == text:
            continue                                          # 沒變就不重寫，避免無意義的 git 差異
        with gzip.GzipFile(f, "wb", mtime=0) as fo:
            fo.write(text.encode("utf-8"))
        months = sorted(new["ym"].unique())
        print(f"月營收快照 {f.relative_to(ROOT)}：{months[0]}～{months[-1]}，{len(months)} 個月，"
              f"{len(new):,} 筆（{f.stat().st_size / 1024:,.0f} KB）")
        n_written += 1
    print(f"月營收快照：最新月份 {latest // 100}/{latest % 100:02d}，更新 {n_written} 個年度檔")
    return n_written


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--revenue-only", action="store_true", help="只更新月營收快照")
    a = ap.parse_args()
    publish_revenue()
    if a.revenue_only:
        print("完成。請 commit data/mops_revenue/ 再 push。")
        return 0
    done = 0
    for sub, (multi, csvs) in JOBS.items():
        src = SRC / sub
        runs = ([d for d in src.iterdir() if d.is_dir() and (d / "summary.json").exists()] if multi and src.exists()
                else [src] if (src / "summary.json").exists() else [])
        if not runs:
            print(f"略過 {sub}：mcp_output/{sub}/ 沒有回測結果")
            continue
        for r in runs:
            dst = DST / sub / r.name if multi else DST / sub
            size = _copy_run(r, dst, csvs)
            print(f"{r.relative_to(ROOT)} → {dst.relative_to(ROOT)}（{size / 1024:,.0f} KB）")
            done += 1
    if done:
        print("完成。請 commit backtest_results/ 與 data/mops_revenue/ 再 push，Streamlit Cloud 才會更新。")
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
