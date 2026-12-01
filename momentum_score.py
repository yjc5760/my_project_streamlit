# momentum_score.py
"""
月營收選股的「動能分數」（0～4 分，每項 1 分）—— 選股頁與回測共用同一個函式。

  ① 鈍化   ：近 60 個交易日內出現過日 KD 高檔鈍化（K ≥ 80 連續 3 天）
  ② 週K向上：當週即時週 K > 上週 K（本週未收完也算一根）
  ③ 多頭排列：I 值（階梯訊號）= 2 或 3
  ④ 突破價值區：收盤 > 125 日成交量分佈的價值區上緣（VAH，涵蓋 70% 成交量）

全部只用 before（換股日）以前的日線：回測時 before＝換股日，選股頁用「換股基準日」或明天。
為了讓雲端（只抓約 300 天日線）和回測結果一致，一律只取 before 以前最近 LOOKBACK 根日線計算。

回測（backtest_momentum_score.py，2019-04～2026-10）：月營收前 20＋均量 中依分數取 8 檔，
年化 58.7% vs 前 20 全買 42.1%（基準 16.4%），最大回撤 −27.9% vs −33.8%。
"""
from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd

from indicators import rolling_volume_profile, tw_kd

MOM_TOP_N = 8                  # 依分數取幾檔（回測最佳 t 值）
LOOKBACK = 190                 # 計算用的日線根數（約 300 個日曆天）
STALL_K, STALL_RUN, STALL_WINDOW = 80.0, 3, 60
POC_N, POC_BIN_PCT, POC_VA_PCT = 125, 1.0, 70.0
FLAGS = ["鈍化", "週K向上", "多頭排列", "突破價值區"]
FLAG_HELP = {
    "鈍化": "近 60 個交易日內出現過日 KD 高檔鈍化（K ≥ 80 連續 3 天）",
    "週K向上": "當週即時週 K > 上週 K",
    "多頭排列": "I 值 = 2 或 3（5／20／60 日均線多頭排列）",
    "突破價值區": "收盤 > 近 125 日成交量分佈的價值區上緣（VAH）",
}


def _ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    cols = {c: c.lower() for c in df.columns if c.lower() in ("open", "high", "low", "close", "volume")}
    out = df.rename(columns=cols)[["high", "low", "close", "volume"]].astype(float)
    out.index = pd.to_datetime(out.index)
    return out.sort_index().dropna(subset=["close"])


def stair_i(close: pd.Series) -> np.ndarray:
    """I 值（階梯訊號），和 stock_analyzer._calculate_stair_signal 相同。"""
    s5, s20, s60 = (close.rolling(n).mean().to_numpy() for n in (5, 20, 60))
    with np.errstate(invalid="ignore", divide="ignore"):
        a, b, c = (s5 - s20) / s20 * 100, (s20 - s60) / s60 * 100, (s5 - s60) / s60 * 100
    sig = np.where((a >= c) & (c >= b), 1, np.where((c >= a) & (a >= b), 2, np.where((c >= b) & (b >= a), 3,
          np.where((b >= c) & (c >= a), -1, np.where((b >= a) & (a >= c), -2, -3))))).astype(float)
    sig[(np.abs(a - b) < 0.1) & (np.abs(b - c) < 0.1)] = 0
    sig[np.isnan(a) | np.isnan(b) | np.isnan(c)] = np.nan
    return sig


def _weekly_k_now(d: pd.DataFrame) -> tuple[float, float]:
    """最後一天的即時週 K 與上週 K（本週未收完也算一根）。"""
    wk = d.index.to_period("W-FRI")
    W = d.groupby(wk).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    k, _ = tw_kd(W["high"], W["low"], W["close"])
    k = k.to_numpy()
    return (k[-1], k[-2]) if len(k) >= 2 else (np.nan, np.nan)


def _stalled_recently(dk: np.ndarray) -> bool:
    """最後 STALL_WINDOW+1 根內，有沒有一段 K ≥ 80 連續 ≥ 3 天、且結束（或仍在進行）在這段期間內。"""
    hot = dk >= STALL_K
    run = 0
    start = len(dk) - 1 - STALL_WINDOW
    for i, h in enumerate(hot):
        run = run + 1 if h else 0
        if run >= STALL_RUN and i >= start:
            return True
    return False


def momentum_features(price: pd.DataFrame, before: pd.Timestamp | None = None) -> dict:
    """
    price：日線（open/high/low/close/volume，大小寫皆可），before：只用這天以前（不含）的資料；None＝全部。
    回傳 {鈍化, 週K向上, 多頭排列, 突破價值區, 動能分數, I值, VAH}；資料不足（< 61 根）回傳 {}。
    """
    d = _ohlcv(price)
    if before is not None:
        d = d[d.index < pd.Timestamp(before)]
    d = d.iloc[-LOOKBACK:]
    if len(d) < 61:
        return {}
    dk, _ = tw_kd(d["high"], d["low"], d["close"])
    wk, wk_prev = _weekly_k_now(d)
    iv = stair_i(d["close"])[-1]
    _, _, vah = rolling_volume_profile(d["high"], d["low"], d["volume"], POC_N, POC_BIN_PCT, POC_VA_PCT)
    close = float(d["close"].iloc[-1])
    f = {"鈍化": _stalled_recently(dk.to_numpy()),
         "週K向上": bool(wk > wk_prev),
         "多頭排列": iv in (2.0, 3.0),
         "突破價值區": bool(close > vah[-1]) if not np.isnan(vah[-1]) else False}
    f["動能分數"] = int(sum(f[k] for k in FLAGS))
    f["I值"], f["VAH"] = iv, float(vah[-1])
    return f


def add_momentum(view: pd.DataFrame, price_fn: Callable[[str], pd.DataFrame], before: pd.Timestamp) -> pd.DataFrame:
    """在名單加上 動能分數 與四個條件欄（✓／空白）。抓不到日線的分數為 NaN。"""
    out = view.copy()
    feats = []
    for code in out["代碼"].astype(str).str.strip():
        try:
            feats.append(momentum_features(price_fn(code), before))
        except Exception:                          # noqa: BLE001  抓不到日線
            feats.append({})
    out["動能分數"] = pd.Series([f.get("動能分數", np.nan) for f in feats], index=out.index, dtype="float64")
    for k in FLAGS:
        out[k] = ["✓" if f.get(k) else ("" if f else None) for f in feats]
    return out


def pick_by_momentum(view: pd.DataFrame, n: int = MOM_TOP_N) -> pd.DataFrame:
    """依動能分數由高到低取 n 檔；同分依原排名（最弱月超越前高）。加上「動能排名」。"""
    if view.empty:
        return view.assign(動能排名=pd.Series(dtype="int64"))
    rank = view["排名"] if "排名" in view else pd.Series(range(1, len(view) + 1), index=view.index)
    v = view.assign(_s=view["動能分數"].fillna(-1), _r=rank)
    v = v.sort_values(["_s", "_r"], ascending=[False, True], kind="stable").head(n).drop(columns=["_s", "_r"])
    v.insert(0, "動能排名", range(1, len(v) + 1))
    return v
