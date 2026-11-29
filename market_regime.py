# market_regime.py
"""
大盤狀態（市場濾網）：判斷每個交易日收盤時大盤處在多頭、盤整或空頭。

給 backtest_103 用來把交易依「訊號日當天收盤的大盤狀態」分組，看策略在哪種市場有效；
訊號日收盤就知道大盤狀態，隔日開盤才進場，所以沒有用到未來資料。

指數來源（兩種都會算）：
- 加權指數 TAIEX：.cache/bt103/taiex.csv，用 `python backtest_103.py fetch-index` 從 FinMind 抓（需網路）
- 全市場等權指數：回測時用股票池每天的還原收盤報酬等權平均算出（不需網路，和回測基準同一批股票）
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
TAIEX_FILE = ROOT / ".cache" / "bt103" / "taiex.csv"

# (濾網名稱, regimes() 的欄位)；欄位值 1＝符合、0＝不符合、NaN＝資料不足（不列入）
FILTERS = [
    ("大盤在季線上", "above_ma60"),
    ("大盤月線＞季線", "ma20_gt_ma60"),
    ("大盤在年線上", "above_ma200"),
    ("大盤近20日上漲", "ret20_up"),
]
STATES = ("多頭", "盤整", "空頭")
STATE_RULE = "多頭＝收盤＞季線且月線＞季線；空頭＝收盤＜季線且月線＜季線；其餘為盤整"


def regimes(close: pd.Series) -> pd.DataFrame:
    """
    依指數收盤價算每日大盤狀態。均線暖機不足的日子為 NaN（狀態為 None）。
    回傳欄位：close、ma20、ma60、ma200、above_ma60、ma20_gt_ma60、above_ma200、ret20_up、state。
    """
    c = close.astype(float).sort_index()
    ma20 = c.rolling(20, min_periods=20).mean()
    ma60 = c.rolling(60, min_periods=60).mean()
    ma200 = c.rolling(200, min_periods=200).mean()
    ret20 = c / c.shift(20) - 1

    def flag(cond: pd.Series, *need: pd.Series) -> pd.Series:
        out = cond.astype(float)
        for s in need:
            out[s.isna()] = np.nan
        return out

    R = pd.DataFrame({"close": c, "ma20": ma20, "ma60": ma60, "ma200": ma200}, index=c.index)
    R["above_ma60"] = flag(c > ma60, ma60)
    R["ma20_gt_ma60"] = flag(ma20 > ma60, ma20, ma60)
    R["above_ma200"] = flag(c > ma200, ma200)
    R["ret20_up"] = flag(ret20 > 0, ret20)
    bull = (c > ma60) & (ma20 > ma60)
    bear = (c < ma60) & (ma20 < ma60)
    state = pd.Series(np.where(bull, "多頭", np.where(bear, "空頭", "盤整")), index=c.index, dtype=object)
    state[ma60.isna() | ma20.isna()] = None
    R["state"] = state
    return R


def equal_weight_index(daily_ret: pd.Series) -> pd.Series:
    """每日等權平均報酬 → 指數（起點 100）。缺值當 0。"""
    r = daily_ret.sort_index().fillna(0.0)
    return 100 * (1 + r).cumprod()


def load_taiex(path: Path | None = None) -> pd.Series | None:
    """讀加權指數收盤（index＝日期）。沒有檔案或格式不對回傳 None。"""
    path = path or TAIEX_FILE
    if not path.exists():
        return None
    try:
        df = pd.read_csv(path, parse_dates=["date"])
        s = df.set_index("date")["close"].astype(float).sort_index()
        return s[s > 0] if len(s) else None
    except Exception:
        return None


def fetch_taiex(start: str = "2017-06-01", path: Path | None = None) -> Path:
    """從 FinMind 抓加權指數日線（data_id=TAIEX）存成 CSV（date, open, high, low, close）。需網路。"""
    import finmind_client
    path = path or TAIEX_FILE
    df = finmind_client.fetch("TaiwanStockPrice", "TAIEX", start)
    out = pd.DataFrame({"date": pd.to_datetime(df["date"]), "open": df["open"], "high": df["max"],
                        "low": df["min"], "close": df["close"]})
    out = out[out["close"] > 0].drop_duplicates("date").sort_values("date")
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)
    return path


def current_state(close: pd.Series) -> dict:
    """最新一天的大盤狀態（給選股畫面顯示）。"""
    R = regimes(close).dropna(subset=["ma60"])
    if R.empty:
        return {}
    last = R.iloc[-1]
    return {"日期": R.index[-1].date(), "收盤": round(float(last["close"]), 2), "狀態": last["state"],
            **{name: bool(last[col]) if not pd.isna(last[col]) else None for name, col in FILTERS}}
