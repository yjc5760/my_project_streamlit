# publish_backtests.py
"""
把本機回測結果複製進版控，讓 Streamlit Cloud 的「回測結果」頁面也看得到。

    .venv-mcp\\Scripts\\python publish_backtests.py

mcp_output/（不進版控）→ backtest_results/（進版控），只複製頁面要讀的檔案，CSV 壓成 .csv.gz：
  - backtest_103/<版本>/：summary.json、trades.csv、market_index.csv
  - backtest_revenue/   ：summary.json、monthly.csv、picks.csv
每次執行會先清掉 backtest_results/ 裡對應的舊檔，再整份重寫。執行完記得 commit backtest_results/。
"""
from __future__ import annotations

import gzip
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "mcp_output"
DST = ROOT / "backtest_results"

JOBS = {  # 子資料夾: (是否有多個版本, 要複製的 CSV)
    "backtest_103": (True, ("trades", "market_index")),
    "backtest_revenue": (False, ("monthly", "picks")),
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


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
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
        print("完成。請 commit backtest_results/ 再 push，Streamlit Cloud 才會更新。")
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
