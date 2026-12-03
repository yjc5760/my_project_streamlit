# services.py
"""
選股流程的共用邏輯（不依賴 Streamlit）。

streamlit_app.py（網頁）和 mcp_server.py（AI 工具）都呼叫這裡，
篩選規則只寫一份，兩邊結果一定一致。

個股分析函式（analyze_fn）由呼叫端注入，各自決定快取方式：
    analyze_fn(code: str) -> dict   # 格式同 stock_analyzer.analyze_stock(with_chart=False)
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from concentration_1day import filter_stock_data
from local_screener import Screen103Params, ScreenerError, screen_103
from quality_screener import QualityParams, fetch_ocf_ytd, screen_quality
from revenue_screener import RevenueParams, screen_revenue
from scrape_utils import ScrapeError, lkg_load, lkg_save
from stock_information_plot import fetch_major_holders

AnalyzeFn = Callable[[str], dict]
ProgressFn = Callable[[int, int, str], None]

MAX_WORKERS = 4                                   # FinMind 併發上限，避免限流
_COMMON_STOCK_RE = re.compile(r'^[1-9]\d{3}$')    # 普通股：4 碼、非 0 開頭

YAHOO_RANK_URL = {
    "上市": "https://tw.stock.yahoo.com/rank/change-up?exchange=TAI",
    "上櫃": "https://tw.stock.yahoo.com/rank/change-up?exchange=TWO",
}


def is_common_stock(code) -> bool:
    """排除 ETF／ETN／權證等（FinMind 常查無日線的商品）。"""
    return bool(_COMMON_STOCK_RE.match(str(code).strip()))


# ──────────────────────────────────────────────────────────────────────────────
# 上次成功結果（last-known-good）
# ──────────────────────────────────────────────────────────────────────────────
def with_lkg(key: str, fn, *args, save: bool = True):
    """
    執行 fn(*args)；成功就存檔。抓取失敗（ScrapeError／ScreenerError）時改回傳上次成功結果。
    回傳 (data, stale)：stale 為 None 表示最新資料，否則為 (saved_at, 錯誤)。
    save=False：不在這裡存檔，由呼叫端在「真的抓到新資料」時自己呼叫 lkg_save
    （Streamlit 的快取函式內），避免每次畫面重跑都把同一份快取結果重寫一次、存檔時間也跟著失真。
    """
    try:
        data = fn(*args)
    except (ScrapeError, ScreenerError) as e:
        old = lkg_load(key)
        if old is None:
            raise
        return old[0], (old[1], e)
    if save:
        lkg_save(key, data)
    return data, None


# ──────────────────────────────────────────────────────────────────────────────
# 個股批次分析
# ──────────────────────────────────────────────────────────────────────────────
def batch_analyze(codes, analyze_fn: AnalyzeFn, progress_cb: ProgressFn | None = None,
                  max_workers: int = MAX_WORKERS) -> dict[str, dict]:
    """並發分析多檔股票；自動去除空值與重複代碼。回傳 {code: result}。"""
    uniq = list(dict.fromkeys(str(c).strip() for c in codes
                              if c is not None and str(c).strip() not in ("", "nan")))
    results: dict[str, dict] = {}
    if not uniq:
        return results
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(analyze_fn, c): c for c in uniq}
        for i, f in enumerate(as_completed(futs), 1):
            code = futs[f]
            try:
                results[code] = f.result()
            except Exception as e:                # noqa: BLE001
                results[code] = {'status': 'error', 'error_type': 'unknown', 'message': str(e)}
            if progress_cb:
                progress_cb(i, len(uniq), code)
    return results


def indicator_values(result: dict) -> dict:
    """analyze 結果 → {'k', 'd', 'i_value', 'avg_vol_5'}；失敗時為空 dict。"""
    return result.get('indicators', {}) if result.get('status') == 'success' else {}


def is_no_data(result: dict) -> bool:
    return result.get('error_type') == 'no_data'


# ──────────────────────────────────────────────────────────────────────────────
# 1日籌碼集中度
# ──────────────────────────────────────────────────────────────────────────────
CONCENTRATION_RULES = ("5日集中度 > 10日集中度", "10日集中度 > 20日集中度",
                       "5日與10日集中度皆 > 0")


def filter_concentration(raw: pd.DataFrame, min_volume: int) -> pd.DataFrame:
    """套集中度條件＋10日均量門檻，只留普通股。欄位異常時 raise ValueError。"""
    df = filter_stock_data(raw, min_volume=min_volume)
    if df is None:
        raise ValueError("籌碼集中度資料欄位異常，無法篩選（來源網頁可能改版）")
    return df[df['代碼'].map(is_common_stock)].copy()


# ──────────────────────────────────────────────────────────────────────────────
# 漲幅排行榜
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class RankingResult:
    n_prelim: int = 0                                 # 通過股價／漲幅條件的檔數（已排除非普通股）
    passed: list = field(default_factory=list)        # 通過量能條件：{stock_info, indicators, estimated_volume_lots, avg_vol_5_lots}
    errors: list = field(default_factory=list)        # 分析失敗：{stock_info, error, error_type}
    no_data: list = field(default_factory=list)       # FinMind 查無資料：['名稱(代碼)']
    excluded: list = field(default_factory=list)      # 非普通股：['名稱(代碼)']


def prelim_ranking(df: pd.DataFrame, min_price: float, min_change: float
                   ) -> tuple[pd.DataFrame, list[str]]:
    """股價、漲幅初篩，並排除非普通股。回傳 (通過者, 被排除的非普通股)。"""
    df = df.copy()
    for col in ['Price', 'Change Percent', 'Estimated Volume']:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce')
    df = df[(df['Price'] > min_price) & (df['Change Percent'] > min_change)]
    df = df.dropna(subset=['Price', 'Change Percent', 'Estimated Volume'])
    common = df['Stock Symbol'].map(is_common_stock)
    excluded = [f"{n}({c})" for c, n in zip(df.loc[~common, 'Stock Symbol'], df.loc[~common, 'Stock Name'])]
    return df[common].copy(), excluded


def screen_ranking(df: pd.DataFrame, analyze_fn: AnalyzeFn, min_price: float, min_change: float,
                   vol_ratio: float, progress_cb: ProgressFn | None = None) -> RankingResult:
    """排行榜三條件：成交價 > min_price、漲幅 > min_change、預估量 > vol_ratio × 前5日均量。"""
    out = RankingResult()
    if df is None or df.empty:
        return out
    pre, out.excluded = prelim_ranking(df, min_price, min_change)
    out.n_prelim = len(pre)
    cache = batch_analyze(pre['Stock Symbol'].astype(str).tolist(), analyze_fn, progress_cb)
    for info in pre.to_dict('records'):
        code = str(info['Stock Symbol']).strip()
        res = cache.get(code, {})
        if res.get('status') == 'success':
            ind = res.get('indicators', {})
            avg5_lots = (ind.get('avg_vol_5') or 0) / 1000
            est = info.get('Estimated Volume')
            if pd.notna(est) and avg5_lots > 0 and est > vol_ratio * avg5_lots:
                out.passed.append({'stock_info': info, 'indicators': ind,
                                   'estimated_volume_lots': est, 'avg_vol_5_lots': avg5_lots})
        elif is_no_data(res):
            out.no_data.append(f"{info.get('Stock Name', '')}({code})")
        else:
            out.errors.append({'stock_info': info, 'error': res.get('message', '未知錯誤'),
                               'error_type': res.get('error_type', 'unknown')})
    rank = lambda r: r['stock_info'].get('Rank') if pd.notna(r['stock_info'].get('Rank')) else 999  # noqa: E731
    out.passed.sort(key=rank)
    out.errors.sort(key=rank)
    return out


# ──────────────────────────────────────────────────────────────────────────────
# 我的選股103／月營收選股（本機計算）
# ──────────────────────────────────────────────────────────────────────────────
def run_screen_103(params: dict) -> dict:
    """失敗時 raise ScreenerError（不回傳 None，避免快取住失敗結果）。"""
    res = screen_103(params=Screen103Params(**params))
    n_cand = len(res.detail) + len(res.errors)
    if n_cand and len(res.errors) * 2 > n_cand:
        raise ScreenerError(
            f"細篩有 {len(res.errors)}/{n_cand} 檔抓不到日線，可能是 FinMind 限流，請稍後再試")
    return {
        'matches': res.matches, 'trade_date': res.trade_date, 'prev_date': res.prev_date,
        'source': res.source, 'universe_size': res.universe_size, 'n_candidates': n_cand,
        'errors': res.errors, 'notes': res.notes,
        'histories': res.histories,          # 符合者的日線：算 I 值、畫圖都用它，不再重抓
    }


# 月營收選股「回測驗證版」：backtest_revenue.py 回測 2019～2026 的設定（排名版＋流動性）
REV_TOP_N = 20
REV_MIN_VOL_LOTS = 500.0
REV_ANNOUNCE_DAY = 11          # 月營收法定次月 10 日前公告 → 11 日起才確定全部公告，換股日＝11 日起第一個交易日


def _shift_ym(ym: int, k: int) -> int:
    y, m = divmod(ym, 100)
    i = y * 12 + (m - 1) + k
    return (i // 12) * 100 + i % 12 + 1


def revenue_cutoff(ym: int) -> pd.Timestamp:
    """資料月份 ym 的換股基準日：次月 11 日（換股日＝這天起第一個交易日；均量只用這天以前的日線）。"""
    nxt = _shift_ym(ym, 1)
    return pd.Timestamp(nxt // 100, nxt % 100, REV_ANNOUNCE_DAY)


def revenue_rebalance_date(ym: int, cal: pd.DatetimeIndex) -> pd.Timestamp | None:
    """資料月份 ym 的換股日：次月 11 日起第一個交易日（cal＝交易日曆）。"""
    i = cal.searchsorted(revenue_cutoff(ym))
    return cal[i] if i < len(cal) else None


def vol20_lots_asof(price: pd.DataFrame, before: pd.Timestamp, n: int = 20) -> float | None:
    """before 以前（不含）最近 n 個交易日的平均成交量（張）。price 需有 Volume 或 volume 欄（股）。"""
    col = "Volume" if "Volume" in price else "volume"
    v = price[col].dropna()
    v = v[v.index < before].iloc[-n:]
    return float(v.mean()) / 1000 if len(v) == n else None


def parse_ym(text) -> int | None:
    """'2026/10' → 202610"""
    m = re.match(r"^\s*(\d{4})/(\d{1,2})", str(text))
    return int(m.group(1)) * 100 + int(m.group(2)) if m else None


def previous_ranked(params: dict, cur_ym: int, price_fn: Callable[[str], pd.DataFrame],
                    top_n: int = REV_TOP_N, min_vol_lots: float = REV_MIN_VOL_LOTS) -> tuple[int, pd.DataFrame]:
    """上一個資料月份的回測驗證版名單（均量用當時換股日以前的 20 日）。回傳 (上月 ym, 名單)。"""
    from revenue_screener import screen_month
    prev = _shift_ym(cur_ym, -1)
    matches = screen_month(prev // 100, prev % 100, RevenueParams(**params))[0]
    cutoff = revenue_cutoff(prev)
    return prev, rank_revenue(matches, lambda c: vol20_lots_asof(price_fn(c), cutoff), top_n, min_vol_lots)


REBALANCE_ORDER = {"買進": 0, "續抱": 1, "賣出": 2}


def rebalance_list(cur: pd.DataFrame, prev: pd.DataFrame) -> pd.DataFrame:
    """本月與上月名單 → 換股清單：買進（新進）、續抱、賣出（跌出名單），附兩個月的排名。"""
    def ranks(df):
        if df is None or df.empty:
            return {}
        return {str(c).strip(): (int(r), n) for c, r, n in zip(df["代碼"], df["排名"], df["名稱"])}
    rc, rp = ranks(cur), ranks(prev)
    rows = []
    for code in dict.fromkeys([*rc, *rp]):
        act = "續抱" if code in rc and code in rp else ("買進" if code in rc else "賣出")
        rows.append({"動作": act, "代碼": code, "名稱": (rc.get(code) or rp.get(code))[1],
                     "本月排名": rc[code][0] if code in rc else None,
                     "上月排名": rp[code][0] if code in rp else None})
    out = pd.DataFrame(rows, columns=["動作", "代碼", "名稱", "本月排名", "上月排名"])
    if out.empty:
        return out
    out["_o"] = out["動作"].map(REBALANCE_ORDER)
    out["_r"] = out["本月排名"].fillna(out["上月排名"])
    return out.sort_values(["_o", "_r"]).drop(columns=["_o", "_r"]).reset_index(drop=True)


def revenue_rebalance_day(ym: int, is_trading_day: Callable) -> pd.Timestamp:
    """資料月份 ym 的換股日：次月 11 日起第一個交易日（is_trading_day(date) → bool；沒有日線日曆時用）。"""
    d = revenue_cutoff(ym)
    for _ in range(30):
        if is_trading_day(d.date()):
            return d
        d += pd.Timedelta(days=1)
    return revenue_cutoff(ym)


def revenue_rebalance_plan(matches: pd.DataFrame, params: dict, price_fn: Callable[[str], pd.DataFrame],
                           today: pd.Timestamp, mom_n: int | None = None, top_n: int = REV_TOP_N,
                           min_vol_lots: float = REV_MIN_VOL_LOTS) -> dict:
    """
    本月換股計畫（選股頁「換股清單」的無介面版，MCP／排程用）：
    本月名單（前 top_n＋均量；mom_n 有值時再依動能分數取 mom_n 檔）、上月同規則名單、買進／續抱／賣出。
    均量與動能分數都只用各自換股基準日以前的日線；還沒到基準日就用到 today 為止（名單可能不完整）。
    """
    from momentum_score import add_momentum, pick_by_momentum
    cur_ym = max((parse_ym(v) or 0) for v in matches["營收月份"])
    cutoff = revenue_cutoff(cur_ym)
    before = min(cutoff, pd.Timestamp(today).normalize() + pd.Timedelta(days=1))
    cur = rank_revenue(matches, lambda c: vol20_lots_asof(price_fn(c), before), top_n, min_vol_lots)
    prev_ym, prev = previous_ranked(params, cur_ym, price_fn, top_n, min_vol_lots)
    if mom_n:
        cur = pick_by_momentum(add_momentum(cur, price_fn, before), mom_n)
        prev = pick_by_momentum(add_momentum(prev, price_fn, revenue_cutoff(prev_ym)), mom_n)
        a, b = (d.assign(排名=d["動能排名"]) for d in (cur, prev))
    else:
        a, b = cur, prev
    return {"cur_ym": cur_ym, "prev_ym": prev_ym, "cutoff": cutoff, "before": before,
            "complete": pd.Timestamp(today).normalize() >= cutoff,
            "current": cur, "previous": prev, "actions": rebalance_list(a, b)}


def rank_revenue(matches: pd.DataFrame, vol_fn: Callable[[str], float | None],
                 top_n: int = REV_TOP_N, min_vol_lots: float = REV_MIN_VOL_LOTS) -> pd.DataFrame:
    """
    依「最弱月超越前高(%)」由大到小，跳過 20 日均量（張）低於 min_vol_lots 或取不到的，取前 top_n 檔。
    vol_fn(code) → 20 日均量（張）；依排名順序呼叫，湊滿 top_n 就停（MCP 可以邊抓邊選）。
    回傳入選列，加上「排名」「20日均量(張)」。
    """
    if matches is None or matches.empty:
        return pd.DataFrame(columns=["排名", *(matches.columns if matches is not None else []), "20日均量(張)"])
    df = matches.reset_index(drop=True).sort_values("最弱月超越前高(%)", ascending=False, kind="stable")
    picked: list[tuple] = []
    for idx, code in zip(df.index, df["代碼"]):
        if len(picked) >= top_n:
            break
        try:
            v = vol_fn(str(code).strip())
        except Exception:                          # noqa: BLE001  抓不到量 → 跳過
            v = None
        if v is None or pd.isna(v) or v < min_vol_lots:
            continue
        picked.append((idx, float(v)))
    out = df.loc[[i for i, _ in picked]].copy()
    out["20日均量(張)"] = [round(v) for _, v in picked]
    out.insert(0, "排名", range(1, len(out) + 1))
    return out


def run_screen_revenue(params: dict) -> dict:
    res = screen_revenue(params=RevenueParams(**params))
    n_cand = len(res.detail) + len(res.errors)
    if n_cand and len(res.errors) * 2 > n_cand:
        raise ScreenerError(
            f"歷年同期比較有 {len(res.errors)}/{n_cand} 檔抓不到公開資訊觀測站月營收，請稍後再試")
    return {
        'matches': res.matches, 'months_loaded': res.months_loaded,
        'universe_size': res.universe_size, 'n_candidates': n_cand,
        'errors': res.errors, 'notes': res.notes,
    }


def run_screen_quality(rev_matches: pd.DataFrame, params: dict, price_fn) -> dict:
    """
    四條件選股（月營收選股結果再加篩）。price_fn(code) 由呼叫端注入（各自的日線快取）；
    大戶週資料用 fetch_major_holders、現金流量表用 FinMind。
    """
    res = screen_quality(rev_matches, price_fn, fetch_major_holders, fetch_ocf_ytd, QualityParams(**params))
    return {'matches': res.matches, 'detail': res.detail, 'funnel': res.funnel, 'errors': res.errors}


QUOTE_NOTE_PREFIX = "最新股價取不到"


def fill_quotes_from_prices(df: pd.DataFrame, price_fn) -> tuple[pd.DataFrame, str | None]:
    """
    收盤價／成交張數空白的列（證交所、櫃買連不上時整欄都空），改用個股日線的最後一個交易日補上。
    price_fn(code) 回傳日線（DatetimeIndex，欄位 close／volume，volume 單位：股）；
    畫面上傳入已快取的 FinMind 日線（技術分析剛抓過，不會多打 API）。
    回傳 (補好的表, 說明文字或 None)。
    """
    df = df.copy()
    for col in ("收盤價", "成交張數"):
        if col not in df.columns:
            df[col] = np.nan
    need = df["收盤價"].isna() | df["成交張數"].isna()
    if not need.any():
        return df, None
    dates, n_filled = [], 0
    for i in df.index[need]:
        try:
            p = price_fn(str(df.at[i, "代碼"]).strip())
        except Exception:                                  # 單檔抓不到就留空，不影響其他檔
            continue
        if p is None or len(p) == 0:
            continue
        last = p.iloc[-1]
        if pd.isna(df.at[i, "收盤價"]):
            df.at[i, "收盤價"] = round(float(last["close"]), 2)
        if pd.isna(df.at[i, "成交張數"]):
            df.at[i, "成交張數"] = round(float(last["volume"]) / 1000)
        dates.append(pd.Timestamp(p.index[-1]).date())
        n_filled += 1
    if not n_filled:
        return df, None
    d = max(dates)
    note = (f"收盤價／成交張數改用 FinMind 日線（{d:%Y-%m-%d}）補上 {n_filled} 檔"
            + (f"，另有 {int(need.sum()) - n_filled} 檔取不到" if n_filled < need.sum() else "")
            + (f"；其中有些檔最後交易日早於 {d:%m/%d}（暫停交易等）" if len(set(dates)) > 1 else ""))
    return df, note
