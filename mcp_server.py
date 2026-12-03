# mcp_server.py
"""
台股分析儀 MCP Server（本機 stdio）——讓 Antigravity 等 MCP 客戶端呼叫既有選股／分析功能。

- 只 import 既有模組，不修改 streamlit_app.py；Streamlit Cloud 只跑 streamlit_app.py，不會執行本檔。
- 安裝：pip install -r requirements-mcp.txt（不要把 mcp 加進 requirements.txt）
- 執行：通常由 Antigravity 依 mcp_config.json 自動啟動；手動測試可用
        npx @modelcontextprotocol/inspector python mcp_server.py
"""
from __future__ import annotations

import sys

# stdio 模式下 stdout 專用於 MCP 協定訊息。既有模組會 print 進度，
# 所以先保留真正的 stdout 給協定使用，其餘 print 一律導到 stderr（Antigravity 的連線 log 看得到）。
_PROTOCOL_STDOUT = sys.stdout
sys.stdout = sys.stderr

import json
import os
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
OUT_DIR = ROOT / "mcp_output"          # 個股圖表 HTML 輸出（已列入 .gitignore）
TZ = ZoneInfo("Asia/Taipei")


def _load_finmind_token() -> None:
    """環境變數優先；否則讀 .streamlit/secrets.toml（與 Streamlit 本機執行共用同一份）。"""
    if os.getenv("FINMIND_API_TOKEN"):
        return
    p = ROOT / ".streamlit" / "secrets.toml"
    if p.exists():
        m = re.search(r'^\s*FINMIND_API_TOKEN\s*=\s*["\']([^"\']+)["\']',
                      p.read_text(encoding="utf-8"), re.M)
        if m:
            os.environ["FINMIND_API_TOKEN"] = m.group(1)


_load_finmind_token()

import anyio
import pandas as pd
import twstock
from mcp.server.fastmcp import FastMCP

import services
from local_screener import Screen103Params
from revenue_screener import RevenueParams
from quality_screener import QualityParams
from drawdown_backtest import DEFAULT_THRESHOLDS, run_drawdown_backtest
from financial_snapshot import run_financial_snapshot
from earnings_materials import get_materials
from yahoo_scraper import scrape_yahoo_stock_rankings
from stock_analyzer import analyze_stock, build_chart, fetch_price_history, AnalysisError
from stock_information_plot import (plot_stock_revenue_trend, plot_stock_major_shareholders,
                                    get_stock_code)
from concentration_1day import fetch_stock_concentration_data
from scrape_utils import lkg_key, memoize_ttl
from output_retention import prune_outputs

mcp = FastMCP(
    "tw-stock-analyzer",
    instructions=(
        "台股分析儀工具。選股工具會抓證交所／櫃買／FinMind／Yahoo 等外部資料，"
        "可能需要 30 秒到數分鐘；FinMind 有限流，請勿短時間內重複呼叫同一選股工具。"
        "回傳中的 K、D 為日 KD，I 為 I 值（1 = 偏多訊號）。"
        "stale 欄位不為空時，表示即時抓取失敗、改用上次成功的結果。"
    ),
)

# ──────────────────────────────────────────────────────────────────────────────
# 共用輔助
# ──────────────────────────────────────────────────────────────────────────────


def _records(df: pd.DataFrame | None) -> list[dict]:
    """DataFrame → JSON 安全的 list[dict]（處理 NaN、numpy 型別、日期）。"""
    if df is None or df.empty:
        return []
    return json.loads(df.to_json(orient="records", force_ascii=False, date_format="iso"))


def _num(v, nd: int = 2):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else round(f, nd)


@memoize_ttl(3600, maxsize=300)
def _price_history(code: str) -> pd.DataFrame:
    """
    日線加 1 小時記憶體快取（只快取成功結果，最多 300 檔、淘汰最久沒用的）；
    指標與圖表都從它現算，降低 FinMind 用量。
    """
    return fetch_price_history(code)


def _analyze(code: str, price_data: pd.DataFrame | None = None) -> dict:
    """只算指標、不畫圖（格式同 analyze_stock(with_chart=False)）。"""
    if price_data is None:
        try:
            price_data = _price_history(code)
        except AnalysisError as e:
            return {"status": "error", "error_type": e.kind, "message": str(e)}
    return analyze_stock(code, with_chart=False, price_data=price_data)


def _kdi(result: dict) -> dict:
    if result.get("status") != "success":
        return {"K": None, "D": None, "I": None,
                "analysis_error": result.get("message", "分析失敗")}
    ind = result.get("indicators", {})
    return {"K": _num(ind.get("k")), "D": _num(ind.get("d")), "I": _num(ind.get("i_value"), 0)}


def _with_lkg(key: str, fn, *args):
    """services.with_lkg 的包裝：stale 轉成給 AI 看的一句說明。"""
    data, stale = services.with_lkg(key, fn, *args)
    note = (f"即時抓取失敗（{stale[1]}），改用 {stale[0]:%Y/%m/%d %H:%M} 的上次成功結果"
            if stale else None)
    return data, note


async def _in_thread(fn, *args):
    """耗時的同步爬蟲放到背景執行緒，避免卡住 MCP 事件迴圈。"""
    return await anyio.to_thread.run_sync(lambda: fn(*args))


def _now() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")


# ──────────────────────────────────────────────────────────────────────────────
# 工具 1：1日籌碼集中度選股
# ──────────────────────────────────────────────────────────────────────────────
def _concentration(min_avg_volume: int, with_kd: bool) -> dict:
    raw, stale = _with_lkg("concentration", fetch_stock_concentration_data)
    rows = _records(services.filter_concentration(raw, min_avg_volume))
    skipped: list[str] = []
    if with_kd and rows:
        cache = services.batch_analyze([r["代碼"] for r in rows], _analyze)
        kept = []
        for r in rows:
            res = cache.get(str(r["代碼"]).strip(), {})
            if services.is_no_data(res):
                skipped.append(f"{r.get('股票名稱', '')}({r['代碼']})")
                continue
            r.update(_kdi(res))
            kept.append(r)
        rows = kept
    return {
        "queried_at": _now(),
        "criteria": "、".join(services.CONCENTRATION_RULES) + f"、10日均量 > {min_avg_volume} 張、僅普通股",
        "count": len(rows),
        "stocks": rows,
        "skipped_no_finmind_data": skipped,
        "stale": stale,
    }


@mcp.tool()
async def concentration_pick(min_avg_volume: int = 2000, with_kd: bool = True) -> dict:
    """1日籌碼集中度選股：5日集中度 > 10日 > 20日（皆 > 0）且 10日均量大於門檻的普通股。

    Args:
        min_avg_volume: 10日均量下限（張），預設 2000。
        with_kd: 是否逐檔計算日 K、D 與 I 值（會呼叫 FinMind，較慢）。
    """
    return await _in_thread(_concentration, min_avg_volume, with_kd)


# ──────────────────────────────────────────────────────────────────────────────
# 工具 2：我的選股103（本機計算）
# ──────────────────────────────────────────────────────────────────────────────
def _run_103(params: dict) -> dict:
    res, stale = _with_lkg(lkg_key("screen103", params), services.run_screen_103, params)
    stocks = _records(res["matches"])
    # 細篩已抓過符合者的日線，直接算 I 值，不再呼叫 FinMind
    histories = res.get("histories") or {}
    for r in stocks:
        code = str(r.get("代碼", "")).strip()
        r["I"] = _kdi(_analyze(code, histories.get(code)))["I"] if code in histories else None
    return {
        "queried_at": _now(),
        "trade_date": str(res["trade_date"]),
        "prev_date": str(res["prev_date"]),
        "source": res["source"],
        "params": params,
        "universe_size": res["universe_size"],
        "n_candidates": res["n_candidates"],
        "count": len(stocks),
        "stocks": stocks,
        "fetch_errors": res["errors"],
        "notes": res["notes"],
        "stale": stale,
    }


@mcp.tool()
async def my_stock_103(
    red_k_min: float = 2.5,
    red_k_max: float = 10.0,
    red_k_base: Literal["prev_close", "open"] = "prev_close",
    vol_min: float = 5000,
    ma60_dev_min: float = -5.0,
    ma60_dev_max: float = 5.0,
    wk_max: float = 50.0,
    vol_ratio: float = 1.3,
    poc_filter: bool = False,
    poc_lookback: int = 125,
    poc_tol: float = 3.0,
    poc_allow_above: bool = True,
) -> dict:
    """我的選股103（本機計算，等同 Goodinfo 我的選股103 的 8 個條件）。

    條件：紅K棒幅、成交張數、季線乖離、週K值 ≤ 上限且向上、MA20 < MA60、日K > 日D、今日量 > 倍數 × 昨日量。
    粗篩用證交所＋櫃買行情，細篩逐檔抓 FinMind 日線，約需 1～3 分鐘。

    Args:
        red_k_min: 紅K棒幅下限（%）。
        red_k_max: 紅K棒幅上限（%）。
        red_k_base: 棒幅分母，prev_close＝昨收、open＝開盤價。
        vol_min: 最低成交張數。
        ma60_dev_min: 季線乖離下限（%）。
        ma60_dev_max: 季線乖離上限（%）。
        wk_max: 週K值上限。
        vol_ratio: 量增倍數（今日量 / 昨日量）。
        poc_filter: 是否加上第 9 條件「收盤位於 POC 附近」（成交量分佈）。不論開關，結果都會附 POC、價值區上下緣與距 POC %。
        poc_lookback: 成交量分佈回看交易日數（125 ≈ 26 週、250 ≈ 52 週）。
        poc_tol: 收盤距 POC 容許範圍（%）。
        poc_allow_above: 收盤落在價值區內且 ≥ POC 也算符合。
    """
    params = asdict(Screen103Params(
        red_k_min=red_k_min, red_k_max=red_k_max, red_k_base=red_k_base, vol_min=float(vol_min),
        ma60_dev_min=ma60_dev_min, ma60_dev_max=ma60_dev_max, wk_max=float(wk_max), vol_ratio=vol_ratio,
        poc_filter=poc_filter, poc_lookback=int(poc_lookback), poc_tol=float(poc_tol),
        poc_allow_above=poc_allow_above,
    ))
    return await _in_thread(_run_103, params)


# ──────────────────────────────────────────────────────────────────────────────
# 工具 3：月營收選股（本機計算）
# ──────────────────────────────────────────────────────────────────────────────
def _vol20_lots(code: str) -> float | None:
    from stock_analyzer import avg_volume_before_today
    v = avg_volume_before_today(_price_history(code)["Volume"], 20)
    return v / 1000 if v is not None else None


def _run_rev(params: dict, top_n: int = services.REV_TOP_N,
             min_volume_lots: float = services.REV_MIN_VOL_LOTS) -> dict:
    res, stale = _with_lkg(lkg_key("screen_revenue", params), services.run_screen_revenue, params)
    ranked = services.rank_revenue(res["matches"], _vol20_lots, top_n, min_volume_lots) if top_n > 0 else None
    return {
        "queried_at": _now(),
        "params": params,
        "months_loaded": [list(m) for m in res["months_loaded"]],
        "universe_size": res["universe_size"],
        "n_candidates": res["n_candidates"],
        "count": len(res["matches"]),
        "stocks": _records(res["matches"]),
        **({"backtested_view": {
            "rule": f"依最弱月超越前高排序，跳過 20 日均量 < {min_volume_lots:g} 張，取前 {top_n} 檔"
                    "（backtest_revenue.py 回測 2019～2026 的設定；回測假設每月 11 日後第一個交易日換股）",
            "count": len(ranked), "stocks": _records(ranked)}} if ranked is not None else {}),
        "fetch_errors": res["errors"],
        "notes": res["notes"],
        "stale": stale,
    }


@mcp.tool()
async def monthly_revenue_pick(
    lookback_years: int = 4,
    yoy_min: float = 0.0,
    per_company_month: bool = False,
    top_n: int = 20,
    min_volume_lots: float = 500,
) -> dict:
    """月營收選股（本機計算）：今年每個月都創同期新高。

    今年 1 月～當月逐月檢查：(A) 單月營收都高於過去 N 年同月份最高值；(B) 單月年增率都 > yoy_min。
    結果依「最弱月超越前高(%)」由大到小排序。

    Args:
        lookback_years: 每月營收須高於過去幾年同月份的最高值（預設 4 年）。
        yoy_min: 每月年增率下限（%，須大於此值；預設 0）。
        per_company_month: True＝各公司以自己今年最新公告月份為當月；False＝全市場統一以最新公告月份為當月（未公告者不入選）。
        top_n: 另回傳「回測驗證版」backtested_view：依最弱月超越前高取前 N 檔（預設 20；0＝不算，省下逐檔抓日線）。
        min_volume_lots: 回測驗證版的 20 日均量下限（張，預設 500）。
    """
    params = asdict(RevenueParams(
        yoy_min=float(yoy_min), lookback_years=int(lookback_years), per_company_month=per_company_month,
    ))
    return await _in_thread(_run_rev, params, int(top_n), float(min_volume_lots))


def _last_close(code: str, before: pd.Timestamp) -> tuple[str | None, float | None]:
    try:
        df = _price_history(code)
        c = df["close" if "close" in df else "Close"].dropna()
        c = c[pd.to_datetime(c.index) < before]
        return (str(pd.Timestamp(c.index[-1]).date()), _num(c.iloc[-1])) if len(c) else (None, None)
    except Exception:                               # noqa: BLE001  抓不到日線
        return None, None


def _run_rebalance(params: dict, mom_n: int, top_n: int, min_volume_lots: float) -> dict:
    from market_calendar import is_trading_day, now_tw
    res, stale = _with_lkg(lkg_key("screen_revenue", params), services.run_screen_revenue, params)
    today = pd.Timestamp(now_tw().date())
    plan = services.revenue_rebalance_plan(res["matches"], params, _price_history, today,
                                           mom_n or None, top_n, min_volume_lots)
    cur_ym, prev_ym, cutoff = plan["cur_ym"], plan["prev_ym"], plan["cutoff"]
    day = services.revenue_rebalance_day(cur_ym, is_trading_day)
    acts = plan["actions"].copy()
    px = {c: _last_close(c, plan["before"]) for c in acts["代碼"]} if not acts.empty else {}
    acts["收盤日"] = acts["代碼"].map(lambda c: px[c][0])
    acts["前一收盤"] = acts["代碼"].map(lambda c: px[c][1])
    n_hold = len(plan["current"])
    notes = list(res["notes"])
    if not plan["complete"]:
        notes.append(f"{cur_ym // 100}/{cur_ym % 100:02d} 月營收要到 {cutoff:%m/%d} 才確定全部公告，目前名單可能不完整，不要據此下單")
    if stale:
        notes.append("月營收資料是上次成功的快取（這次抓取失敗），名單可能不是最新")
    return {
        "queried_at": _now(),
        "rule": f"月營收選股 → 最弱月超越前高前 {top_n} 檔（20 日均量 ≥ {min_volume_lots:g} 張）"
                + (f" → 依動能分數取 {mom_n} 檔（同分依排名）" if mom_n else "")
                + "；等權重；換股日開盤買賣（回測假設）",
        "data_month": f"{cur_ym // 100}/{cur_ym % 100:02d}",
        "previous_data_month": f"{prev_ym // 100}/{prev_ym % 100:02d}",
        "rebalance_date": str(day.date()),
        "today_is_rebalance_date": bool(today == day),
        "revenue_complete": bool(plan["complete"]),
        "features_use_prices_before": str(plan["before"].date()),
        "target_weight_pct": _num(100 / n_hold) if n_hold else None,
        "counts": {k: int(v) for k, v in acts["動作"].value_counts().items()} if not acts.empty else {},
        "actions": _records(acts),
        "current_list": _records(plan["current"]),
        "previous_list": _records(plan["previous"]),
        "fetch_errors": res["errors"],
        "notes": notes,
        "stale": stale,
    }


@mcp.tool()
async def revenue_rebalance(
    mom_n: int = 10,
    top_n: int = 20,
    min_volume_lots: float = 500,
) -> dict:
    """月營收選股的每月換股清單：本月名單 vs 上月名單 → 買進／續抱／賣出，附換股日與前一收盤價。

    名單＝月營收選股中「最弱月超越前高」前 top_n 檔（20 日均量 ≥ min_volume_lots 張），再依動能分數取 mom_n 檔。
    回測假設：資料月份次月 11 日起第一個交易日開盤換股、等權重。revenue_complete=False 時名單不完整。

    Args:
        mom_n: 依動能分數取幾檔（預設 10；0＝不看分數，前 top_n 檔全買）。
        top_n: 候選池大小（預設 20）。
        min_volume_lots: 20 日均量下限（張，預設 500）。
    """
    params = asdict(RevenueParams())
    return await _in_thread(_run_rebalance, params, int(mom_n), int(top_n), float(min_volume_lots))


# ──────────────────────────────────────────────────────────────────────────────
# 工具 4、5：漲幅排行榜（上市／上櫃）
# ──────────────────────────────────────────────────────────────────────────────
def _ranking(market: str, min_price: float, min_change: float, vol_ratio: float) -> dict:
    key = "yahoo_rank_otc" if market == "上櫃" else "yahoo_rank_listed"
    df, stale = _with_lkg(key, scrape_yahoo_stock_rankings, services.YAHOO_RANK_URL[market])
    notes = []
    if not stale and df.attrs.get("parser") == "fallback":
        notes.append("Yahoo 主要解析方式失效，已改用備援解析；網頁可能改版，數字請再核對")
    res = services.screen_ranking(df, _analyze, min_price, min_change, vol_ratio)
    if res.excluded:
        notes.append("已排除 ETF／ETN 等非普通股：" + "、".join(res.excluded))
    passed = []
    for r in res.passed:
        info, est, avg5 = r["stock_info"], r["estimated_volume_lots"], r["avg_vol_5_lots"]
        passed.append({
            "排名": info.get("Rank"), "代碼": str(info["Stock Symbol"]).strip(), "名稱": info.get("Stock Name"),
            "成交價": _num(info.get("Price")), "漲跌幅%": _num(info.get("Change Percent")),
            "預估量(張)": _num(est, 0), "5日均量(張)": _num(avg5, 0), "量比": _num(est / avg5),
            "預估量因子": _num(info.get("Factor")),
            **_kdi({"status": "success", "indicators": r["indicators"]}),
        })
    return {
        "queried_at": _now(),
        "market": market,
        "criteria": f"成交價 > {min_price}、漲幅 > {min_change}%、預估成交量 > {vol_ratio} 倍前5日均量、僅普通股",
        "n_after_price_change_filter": res.n_prelim,
        "count": len(passed),
        "stocks": passed,
        "analysis_errors": [{"代碼": str(e["stock_info"]["Stock Symbol"]), "名稱": e["stock_info"].get("Stock Name"),
                             "error_type": e["error_type"], "error": e["error"]} for e in res.errors],
        "skipped_no_finmind_data": res.no_data,
        "notes": notes,
        "stale": stale,
    }


@mcp.tool()
async def gain_ranking(
    market: Literal["上市", "上櫃"] = "上市",
    min_price: float = 35,
    min_change: float = 2.0,
    vol_ratio: float = 2.0,
) -> dict:
    """盤中即時漲幅排行榜（Yahoo 股市）再加上量能篩選，回傳通過者與其日 KD、I 值。

    Args:
        market: 上市 或 上櫃。
        min_price: 最低股價（元）。
        min_change: 最低漲幅（%）。
        vol_ratio: 預估成交量須大於前 5 日均量的倍數。
    """
    return await _in_thread(_ranking, market, min_price, min_change, vol_ratio)


# ──────────────────────────────────────────────────────────────────────────────
# 工具 6：個股分析
# ──────────────────────────────────────────────────────────────────────────────
def _save_fig(fig, path: Path) -> str:
    """存成可離線開啟的 HTML：plotly.min.js 只在 mcp_output/ 放一份，各圖以相對路徑引用（不靠 CDN）。"""
    OUT_DIR.mkdir(exist_ok=True)
    fig.write_html(path, include_plotlyjs="directory", full_html=True)
    return str(path)


def _single(stock: str, save_charts: bool) -> dict:
    code = get_stock_code(stock)
    if not code:
        raise ValueError(f"找不到股票「{stock}」，請輸入代碼（如 2330）或名稱（如 台積電）")
    info = twstock.codes.get(code)
    name = info.name if info else code
    out: dict = {"queried_at": _now(), "code": code, "name": name}

    res = _analyze(code)
    out.update(_kdi(res))
    if res.get("status") == "success":
        avg5 = res.get("indicators", {}).get("avg_vol_5")
        out["5日均量(張)"] = _num(avg5 / 1000, 0) if avg5 else None
    else:
        out["error_type"] = res.get("error_type")

    if save_charts:
        stamp = datetime.now(TZ).strftime("%Y%m%d")
        charts, chart_errors = {}, {}
        if res.get("status") == "success":
            try:     # 用同一份快取日線建圖，不重抓
                fig = build_chart(code, _price_history(code))
                charts["技術分析"] = _save_fig(fig, OUT_DIR / f"{code}_{stamp}_tech.html")
            except Exception as e:              # noqa: BLE001
                chart_errors["技術分析"] = str(e)
        else:
            chart_errors["技術分析"] = res.get("message", "分析失敗")
        for label, slug, fn in (("月營收趨勢", "revenue", plot_stock_revenue_trend),
                                ("大戶股權變化", "holders", plot_stock_major_shareholders)):
            try:
                fig, err = fn(code)
            except Exception as e:             # noqa: BLE001
                fig, err = None, str(e)
            if fig is not None and not err:
                charts[label] = _save_fig(fig, OUT_DIR / f"{code}_{stamp}_{slug}.html")
            else:
                chart_errors[label] = err
        out["chart_files"] = charts
        out["open_hint"] = "在檔案總管雙擊 HTML 即可用瀏覽器開啟；或在 cmd 執行 start \"\" \"<檔案路徑>\""
        out["chart_errors"] = chart_errors
        prune_outputs(OUT_DIR)          # 同一檔同一種圖只留最新一份、超過保存天數的刪除
    return out


@mcp.tool()
async def stock_analysis(stock: str, save_charts: bool = True) -> dict:
    """個股分析：回傳日 K、D、I 值與 5 日均量；可另存技術分析、月營收趨勢、大戶股權變化三張互動圖（HTML）。

    Args:
        stock: 股票代碼或名稱，例如 "2330" 或 "台積電"。
        save_charts: 是否把三張圖存成 HTML 到專案的 mcp_output/ 資料夾，並回傳檔案路徑。
    """
    return await _in_thread(_single, stock, save_charts)


# ──────────────────────────────────────────────────────────────────────────────
# 工具：三大法人買賣超
# ──────────────────────────────────────────────────────────────────────────────
def _institutional(stock: str, days: int, save_chart: bool) -> dict:
    import institutional
    code = get_stock_code(stock)
    if not code:
        raise ValueError(f"找不到股票「{stock}」，請輸入代碼（如 2330）或名稱（如 台積電）")
    info = twstock.codes.get(code)
    name = info.name if info else code
    days = max(5, min(int(days), 240))
    net = institutional.fetch_institutional(code, days)
    try:
        holding = institutional.fetch_shareholding(code)
    except Exception:                           # noqa: BLE001  持股比抓不到不影響買賣超
        holding = None
    out = {"queried_at": _now(), "code": code, "name": name,
           "source": "FinMind TaiwanStockInstitutionalInvestorsBuySell、TaiwanStockShareholding",
           **institutional.summarize(net, holding),
           "近10日明細(張)": _records(net.tail(10).rename_axis("date").reset_index().assign(date=lambda d: d["date"].dt.strftime("%Y-%m-%d")))}
    if save_chart:
        try:
            close = _price_history(code)["close"]
        except Exception:                       # noqa: BLE001
            close = None
        stamp = datetime.now(TZ).strftime("%Y%m%d")
        fig = institutional.plot_institutional(net, close, f"{name} {code} 三大法人買賣超")
        out["chart_file"] = _save_fig(fig, OUT_DIR / f"{code}_{stamp}_institutional.html")
        prune_outputs(OUT_DIR)
    return out


@mcp.tool()
async def institutional_flow(stock: str, days: int = 60, save_chart: bool = False) -> dict:
    """三大法人買賣超（張）：外資、投信、自營商的今日／近 5 日／近 20 日買賣超與連續買賣超天數，
    外資持股比與 20 日變化、外資與投信近 20 日買超占股本，以及 signals（只陳述事實，例如「投信連續買超 4 日」）。

    外資含外資自營商；自營商含避險。連續天數：正＝連續買超、負＝連續賣超。

    Args:
        stock: 股票代碼或名稱，例如 "2344" 或 "華邦電"。
        days: 取最近幾個交易日（5～240，預設 60）；摘要的 5 日／20 日固定。
        save_chart: 是否把「收盤價＋累計買賣超＋每日買賣超」圖存成 HTML 到 mcp_output/。
    """
    return await _in_thread(_institutional, stock, days, save_chart)


# ──────────────────────────────────────────────────────────────────────────────
# 工具 7：四條件選股（月營收選股再加篩）
# ──────────────────────────────────────────────────────────────────────────────
def _run_quality(rev_params: dict, q_params: dict, include_rejected: bool) -> dict:
    rev, stale = _with_lkg(lkg_key("screen_revenue", rev_params), services.run_screen_revenue, rev_params)
    res = services.run_screen_quality(rev["matches"], q_params, _price_history)
    out = {
        "queried_at": _now(),
        "criteria": [
            f"母體：月營收選股（今年每月營收高於前 {rev_params['lookback_years']} 年同月、年增率 > {rev_params['yoy_min']}%）",
            f"② 營收 YoY 持續成長不減速：最近 {q_params['accel_months']} 個月年增率皆 > 0 且逐月不下降",
            "③ 均線：MA5 > MA20 且 MA10 > MA20",
            f"① 大戶（>400 張）持續增加：近 {q_params['holder_weeks']} 週至少 {q_params['holder_min_up']} 週增加、"
            "累計為正、最新一週不減少" + ("；且 8 週前 < 4 週前 < 最新" if q_params["holder_strict"] else ""),
            f"④ 營業現金流：近四季合計（TTM）連續 {q_params['ocf_quarters']} 季上升且 > 0",
        ],
        "params": {**rev_params, **q_params},
        "funnel": res["funnel"],
        "count": len(res["matches"]),
        "stocks": res["matches"],
        "fetch_errors": res["errors"],
        "revenue_notes": rev["notes"],
        "stale": stale,
    }
    if include_rejected:      # 只列過了 ② 的（近乎過關的才有參考價值），避免回傳上百檔
        out["rejected_after_revenue"] = [d for d in res["detail"]
                                         if d["未通過"] and not d["未通過"].startswith("②")]
    return out


@mcp.tool()
async def quality_pick(
    lookback_years: int = 4,
    yoy_min: float = 0.0,
    per_company_month: bool = True,
    accel_months: int = 3,
    holder_weeks: int = 4,
    holder_min_up: int = 3,
    holder_strict: bool = False,
    ocf_quarters: int = 3,
    min_volume_lots: float = 0,
    include_rejected: bool = True,
) -> dict:
    """四條件選股：先跑月營收選股，再依序篩 ② 營收 YoY 不減速 → ③ 均線多頭 → ① 大戶持續增加 → ④ 營業現金流 TTM 上升。

    逐關篩選，沒過前一關就不抓後面的資料；回傳各關通過檔數（funnel）與每檔卡在哪一關。
    大戶資料來自集保週資料（norway.twsthr.info），現金流量表來自 FinMind（最新為已公告的季報）。約需 1～3 分鐘。

    Args:
        lookback_years: 月營收母體：每月營收須高於過去幾年同月最高值。
        yoy_min: 月營收母體：每月年增率下限（%）。
        per_company_month: True＝各公司用自己最新公告月份（月初建議 True，避免未公告者被排除）。
        accel_months: ② 檢查最近幾個月的年增率逐月不下降。
        holder_weeks: ① 觀察最近幾週的大戶持股比例。
        holder_min_up: ① 其中至少幾週增加。
        holder_strict: ① 是否另要求 8 週前 < 4 週前 < 最新（較嚴格）。
        ocf_quarters: ④ 近四季合計營業現金流須連續上升幾季。
        min_volume_lots: 成交張數下限（0＝不限）。
        include_rejected: 是否列出過了 ② 但在後面關卡被刷掉的股票與原因。
    """
    rev_params = asdict(RevenueParams(yoy_min=float(yoy_min), lookback_years=int(lookback_years),
                                      per_company_month=per_company_month))
    q_params = asdict(QualityParams(accel_months=int(accel_months), holder_weeks=int(holder_weeks),
                                    holder_min_up=int(holder_min_up), holder_strict=holder_strict,
                                    ocf_quarters=int(ocf_quarters), min_volume_lots=float(min_volume_lots)))
    return await _in_thread(_run_quality, rev_params, q_params, include_rejected)


# ──────────────────────────────────────────────────────────────────────────────
# 工具 8：回檔門檻回測
# ──────────────────────────────────────────────────────────────────────────────
def _drawdown(stock: str, years: int, thresholds: list[float], lookback: int, horizon: int,
              include_events: bool) -> dict:
    code = get_stock_code(stock)
    if not code:
        raise ValueError(f"找不到股票「{stock}」，請輸入代碼（如 2330）或名稱（如 台積電）")
    info = twstock.codes.get(code)
    res = run_drawdown_backtest(code, years, tuple(sorted(set(thresholds))), lookback, horizon)
    if not include_events:
        res.pop("events")
    return {
        "queried_at": _now(), "code": code, "name": info.name if info else code,
        "method": (f"還原股價（自行還原除權息、面額變更、減資）；收盤價自 {lookback} 日高點回檔達門檻時買進、持有 {horizon} 個交易日；"
                   f"同一波下跌只算第一次觸發（再創 {lookback} 日新高才重新計算）；"
                   f"基準＝回測期間每天買進持有 {horizon} 日的報酬分佈。未滿期的觸發不列入統計。"),
        **res,
    }


@mcp.tool()
async def drawdown_backtest(
    stock: str,
    years: int = 10,
    thresholds: list[float] | None = None,
    lookback: int = 60,
    horizon: int = 60,
    include_events: bool = True,
) -> dict:
    """回檔門檻回測：股價自 N 日高點回檔 X% 時買進、持有 H 個交易日的歷史勝率、報酬中位數、最差報酬與期間最大浮虧，並和「任選一天買進」的基準比較。

    使用還原股價（避免除權息跳空被誤判成回檔）。current 欄位顯示目前距高點幾 %、已達哪些門檻。

    Args:
        stock: 股票代碼或名稱，例如 "2330" 或 "台積電"。
        years: 回測年數（預設 10 年）。
        thresholds: 回檔門檻（%），預設 [10, 15, 20, 25]。
        lookback: 高點的觀察天數（交易日，預設 60）。
        horizon: 觸發後持有天數（交易日，預設 60）。
        include_events: 是否列出每一次觸發的明細。
    """
    return await _in_thread(_drawdown, stock, years, list(thresholds or DEFAULT_THRESHOLDS),
                            lookback, horizon, include_events)


# ──────────────────────────────────────────────────────────────────────────────
# 工具 9：季報指標表
# ──────────────────────────────────────────────────────────────────────────────
def _fin_snapshot(stock: str, quarters: int) -> dict:
    code = get_stock_code(stock)
    if not code:
        raise ValueError(f"找不到股票「{stock}」，請輸入代碼（如 2330）或名稱（如 台積電）")
    info = twstock.codes.get(code)
    return {"queried_at": _now(), "code": code, "name": info.name if info else code,
            "source": "FinMind TaiwanStockFinancialStatements（綜合損益表，單季）、"
                      "TaiwanStockCashFlowsStatement（現金流量表，累計換算單季）",
            **run_financial_snapshot(code, quarters)}


@mcp.tool()
async def financial_snapshot(stock: str, quarters: int = 8) -> dict:
    """季報指標表：最新一季的營收、毛利率、營益率、淨利率、EPS，以及和上一季（QoQ）、去年同季（YoY）的比較；附近 N 季趨勢。

    另做兩個獲利品質檢查：業外收支占稅前淨利比、近四季營業現金流 ÷ 稅後淨利（現金轉換率），
    超過門檻時列在 flags（只陳述數字，不下好壞結論）。
    數字皆來自已公告的季報（FinMind）；業績指引與法說會語氣不在資料中，需另外提供法說會簡報或逐字稿。

    Args:
        stock: 股票代碼或名稱，例如 "2330" 或 "台積電"。
        quarters: 趨勢表列出最近幾季（預設 8）。
    """
    return await _in_thread(_fin_snapshot, stock, quarters)


# ──────────────────────────────────────────────────────────────────────────────
# 工具 10：法說會簡報（公開資訊觀測站）
# ──────────────────────────────────────────────────────────────────────────────
def _earnings(stock: str, n_download: int, years: int, extract_text: bool, debug: bool,
              include_sessions: bool) -> dict:
    code = get_stock_code(stock)
    if not code:
        raise ValueError(f"找不到股票「{stock}」，請輸入代碼（如 2330）或名稱（如 台積電）")
    info = twstock.codes.get(code)
    out = {"queried_at": _now(), "code": code, "name": info.name if info else code,
           "source": "公開資訊觀測站 法人說明會一覽表（t100sb02_1）",
           **get_materials(code, OUT_DIR, n_download, years, extract_text, debug, include_sessions)}
    prune_outputs(OUT_DIR)              # 清掉重複下載的同一份簡報、過期的除錯檔
    return out


@mcp.tool()
async def earnings_call_materials(stock: str, n_download: int = 2, years: int = 2,
                                  extract_text: bool = True, debug: bool = False,
                                  include_sessions: bool = False) -> dict:
    """法說會簡報：查公開資訊觀測站上某公司近幾年的法說會，依簡報檔分組，下載最近 n 份不同的中文簡報 PDF 到 mcp_output/，並抽出文字。

    公司通常每季只在自辦的財報說明會發表一份新簡報，之後的券商論壇都沿用，所以 decks 每一筆＝一份簡報：
    首次發表日、發表場合、是否自辦、沿用場次、影音連結（證交所 irconference 或公司網站）。

    用途：搭配 financial_snapshot 的數字，分析業績指引與前後兩次法說會的說法變化。
    台灣多數公司只上傳簡報、沒有逐字稿；簡報以圖表為主時抽出的文字可能不完整，重要數字請對照 PDF。
    抽文字需要 pypdf（pip install pypdf）；沒安裝時只回傳檔案路徑。

    Args:
        stock: 股票代碼或名稱，例如 "2330" 或 "台積電"。
        n_download: 下載最近幾份不同的簡報（預設 2，方便比較前後兩季）。
        years: 往回查幾年（預設 2）。
        extract_text: 是否抽出 PDF 文字。
        debug: 是否把公開資訊觀測站的原始回應存到 mcp_output/_mops_t100sb02_*.html（排查格式問題用）。
        include_sessions: 是否列出每一場（含券商論壇）的日期、地點與擇要訊息。
    """
    return await _in_thread(_earnings, stock, n_download, years, extract_text, debug, include_sessions)


# ──────────────────────────────────────────────────────────────────────────────
# 啟動（stdio）
# ──────────────────────────────────────────────────────────────────────────────
def main() -> None:
    from io import TextIOWrapper
    from mcp.server.stdio import stdio_server

    removed = prune_outputs(OUT_DIR)
    if removed:
        print(f"[retention] 已清理 mcp_output/ 舊檔 {len(removed)} 個", file=sys.stderr)

    async def _run():
        out = anyio.wrap_file(TextIOWrapper(_PROTOCOL_STDOUT.buffer, encoding="utf-8"))
        async with stdio_server(stdout=out) as (read_stream, write_stream):
            server = mcp._mcp_server
            await server.run(read_stream, write_stream, server.create_initialization_options())

    anyio.run(_run)


if __name__ == "__main__":
    main()
