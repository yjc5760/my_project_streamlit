# rebalance_notify.py
"""
月營收選股「每月換股通知」（GitHub Actions 排程用；不需要本機電腦）

用法：
    python rebalance_notify.py --out rebalance.md            # 今天不是換股日就什麼都不做（不產生檔案）
    python rebalance_notify.py --out rebalance.md --force    # 不管今天是不是換股日都產生（測試用）

規則（和選股頁、回測相同）：月營收選股 → 最弱月超越前高前 20 檔（20 日均量 ≥ 500 張）→ 依動能分數取 10 檔，
等權重；換股日＝資料月份次月 11 日起第一個交易日，開盤買賣。
產生 <out>（Markdown 內文）與 <out>.title（標題一行）；.github/workflows/rebalance.yml 會用它開一則 Issue，
GitHub 再寄通知信。計算失敗時也會產生檔案（內容是錯誤訊息），避免沒有通知被誤以為「本月不用換股」。
"""
from __future__ import annotations

import argparse
import sys
import traceback
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MOM_N = 10


def _ym_txt(ym: int) -> str:
    return f"{ym // 100}/{ym % 100:02d}"


def _table(df: pd.DataFrame, cols: list[str]) -> str:
    if df.empty:
        return "（無）\n"
    fmt = lambda v: "" if v is None or (isinstance(v, float) and v != v) else (f"{v:g}" if isinstance(v, float) else str(v))
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(fmt(r[c]) for c in cols) + " |" for _, r in df.iterrows()]
    return "\n".join(lines) + "\n"


def build(today: pd.Timestamp, mom_n: int = MOM_N, mention: str = "") -> tuple[str, str]:
    """回傳 (標題, Markdown 內文)。"""
    import services
    from market_calendar import is_trading_day
    from revenue_screener import RevenueParams
    from stock_analyzer import fetch_price_history

    price_fn = lru_cache(maxsize=None)(fetch_price_history)
    params = asdict(RevenueParams())
    expect_ym = services._shift_ym(today.year * 100 + today.month, -1)
    res = services.run_screen_revenue(params)
    plan = services.revenue_rebalance_plan(res["matches"], params, price_fn, today, mom_n)
    cur_ym, before = plan["cur_ym"], plan["before"]
    day = services.revenue_rebalance_day(cur_ym, is_trading_day)

    def last_close(code: str):
        try:
            df = price_fn(code)
            c = df["close" if "close" in df else "Close"].dropna()
            c = c[pd.to_datetime(c.index) < before]
            return round(float(c.iloc[-1]), 2) if len(c) else None
        except Exception:                           # noqa: BLE001  抓不到日線
            return None

    acts = plan["actions"].copy()
    acts["前一收盤"] = [last_close(c) for c in acts["代碼"]]
    cur = plan["current"]
    score = dict(zip(cur["代碼"].astype(str), cur["動能分數"])) if "動能分數" in cur else {}
    acts["動能分數"] = [score.get(str(c)) for c in acts["代碼"]]
    n = len(cur)
    w = f"{100 / n:.0f}%" if n else "—"
    cnt = acts["動作"].value_counts()

    warn = []
    if cur_ym != expect_ym:
        warn.append(f"**抓不到 {_ym_txt(expect_ym)} 月營收，以下是用 {_ym_txt(cur_ym)} 的舊資料算的，不要據此下單。**"
                    "請在本機更新月營收快照後重跑，或到選股頁確認。")
    if not plan["complete"]:
        warn.append(f"**{_ym_txt(cur_ym)} 月營收要到 {plan['cutoff']:%m/%d} 才確定全部公告，名單可能不完整。**")
    if today != day:
        warn.append(f"今天（{today:%m/%d}）不是換股日（{day:%m/%d}），這是手動測試產生的清單。")
    warn += [str(x) for x in res["notes"]]
    if res["errors"]:
        warn.append(f"有 {len(res['errors'])} 檔歷年營收抓取失敗，未列入篩選。")

    title = f"{'⚠️ ' if cur_ym != expect_ym or not plan['complete'] else ''}月營收換股通知｜{_ym_txt(cur_ym)} 營收｜換股日 {day:%Y-%m-%d} 開盤"
    sel = lambda a: acts[acts["動作"] == a]
    body = [f"{mention} 換股日 **{day:%Y-%m-%d}** 開盤執行；每檔目標權重 **{w}**（共 {n} 檔）。".strip(), ""]
    if warn:
        body += ["### ⚠️ 注意", *[f"- {x}" for x in warn], ""]
    body += [f"買進 {cnt.get('買進', 0)} 檔、續抱 {cnt.get('續抱', 0)} 檔、賣出 {cnt.get('賣出', 0)} 檔。", "",
             "### 賣出（跌出名單）", _table(sel("賣出"), ["代碼", "名稱", "上月排名", "前一收盤"]),
             "### 買進（新進名單）", _table(sel("買進"), ["代碼", "名稱", "本月排名", "動能分數", "前一收盤"]),
             "### 續抱", _table(sel("續抱"), ["代碼", "名稱", "本月排名", "上月排名", "動能分數", "前一收盤"]),
             "---",
             f"規則：月營收選股 → 最弱月超越前高前 {services.REV_TOP_N} 檔（20 日均量 ≥ {services.REV_MIN_VOL_LOTS:g} 張）"
             f"→ 依動能分數取 {mom_n} 檔；等權重。排名＝動能排名；均量與分數用 {before:%Y-%m-%d} 以前的日線。",
             "開盤即漲停的買不到就不追。本清單依回測規則自動產生，僅供參考，不構成投資建議。"]
    return title, "\n".join(body) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="rebalance.md")
    ap.add_argument("--force", action="store_true", help="今天不是換股日也產生")
    ap.add_argument("--mom-n", type=int, default=MOM_N)
    ap.add_argument("--mention", default="", help="內文開頭要 @ 的 GitHub 帳號（例 @yjc5760）")
    ap.add_argument("--today", default=None, help="測試用：假裝今天是 YYYY-MM-DD")
    a = ap.parse_args()

    import services
    from market_calendar import is_trading_day, now_tw
    today = pd.Timestamp(a.today) if a.today else pd.Timestamp(now_tw().date())
    day = services.revenue_rebalance_day(services._shift_ym(today.year * 100 + today.month, -1), is_trading_day)
    if today != day and not a.force:
        print(f"今天 {today:%Y-%m-%d} 不是換股日（{day:%Y-%m-%d}），不產生通知。")
        return 0
    try:
        title, body = build(today, a.mom_n, a.mention)
    except Exception as e:                          # noqa: BLE001  任何失敗都要通知
        title = f"⚠️ 月營收換股通知失敗｜{today:%Y-%m-%d}"
        body = (f"{a.mention} 換股清單計算失敗：`{type(e).__name__}: {e}`\n\n"
                "請手動打開 Streamlit 月營收選股頁（選股方式「依動能分數再取 M 檔」、M=10）按「產生換股清單」，"
                "或到 Actions 頁重新執行這個 workflow。\n\n```\n" + traceback.format_exc()[-1500:] + "\n```\n")
    out = Path(a.out)
    out.write_text(body, encoding="utf-8")
    out.with_suffix(out.suffix + ".title").write_text(title, encoding="utf-8")
    print(title, "\n", body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
