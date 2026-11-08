# indicators.py
"""共用技術指標。"""
from __future__ import annotations

import numpy as np
import pandas as pd


def tw_kd(high, low, close, n: int = 9, init: float = 50.0) -> tuple[pd.Series, pd.Series]:
    """
    台灣慣用遞迴 KD（Goodinfo、多數看盤軟體採用）：
        RSV = (C - L_n) / (H_n - L_n) * 100     （H_n == L_n 時 RSV = 50）
        K   = K_prev * 2/3 + RSV * 1/3
        D   = D_prev * 2/3 + K   * 1/3          （初始 K = D = init）
    前 n-1 根為 NaN。輸入可為 Series 或 array；回傳 Series（沿用 close 的 index）。
    """
    close = pd.Series(close).reset_index(drop=True) if not isinstance(close, pd.Series) else close
    high = pd.Series(np.asarray(high, dtype=float), index=close.index)
    low = pd.Series(np.asarray(low, dtype=float), index=close.index)
    hh = high.rolling(n).max()
    ll = low.rolling(n).min()
    rng = (hh - ll).to_numpy(dtype=float)
    c = close.to_numpy(dtype=float)
    lo = ll.to_numpy(dtype=float)
    k = np.full(len(c), np.nan)
    d = np.full(len(c), np.nan)
    pk = pd_ = init
    for i in range(len(c)):
        if np.isnan(rng[i]) or np.isnan(c[i]):
            continue
        rsv = 50.0 if rng[i] == 0 else (c[i] - lo[i]) / rng[i] * 100
        pk = pk * 2 / 3 + rsv / 3
        pd_ = pd_ * 2 / 3 + pk / 3
        k[i], d[i] = pk, pd_
    return pd.Series(k, index=close.index), pd.Series(d, index=close.index)


def _vp_edges(lo: float, hi: float, bin_pct: float | None, bin_size: float | None) -> np.ndarray:
    """價格格線。bin_size：固定元數（格線在 bin_size 的整數倍）；否則對數格（每格 bin_pct%，格線固定在 e^(k·s)）。"""
    if bin_size:
        k0, k1 = np.floor(lo / bin_size), np.ceil(hi / bin_size)
        return np.arange(k0, max(k1, k0 + 1) + 1) * bin_size
    s = np.log1p(bin_pct / 100)
    k0, k1 = np.floor(np.log(lo) / s), np.ceil(np.log(hi) / s)
    return np.exp(np.arange(k0, max(k1, k0 + 1) + 1) * s)


def _vp_matrix(h: np.ndarray, l: np.ndarray, v: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """日K均分法：回傳 (天數, 格數) 矩陣，每天的量平均攤到 low～high 間各格；high == low 時整根放進該格。"""
    nb = len(edges) - 1
    flat = h <= l
    span = np.where(flat, 1.0, h - l)
    a = np.clip(edges[None, :-1], l[:, None], h[:, None])
    b = np.clip(edges[None, 1:], l[:, None], h[:, None])
    m = v[:, None] * (b - a) / span[:, None]
    if flat.any():
        m[flat] = 0.0
        j = np.clip(np.searchsorted(edges, h[flat], side="right") - 1, 0, nb - 1)
        m[np.nonzero(flat)[0], j] = v[flat]
    return m


def _value_area(vol: np.ndarray, va_pct: float) -> tuple[int, int, int]:
    """從 POC 往上下擴張，每步納入相鄰格中量較大者（同量往上），直到 ≥ 總量 va_pct%。
    只在有成交的價格範圍內擴張。回傳 (poc 格, 下緣格, 上緣格)。"""
    nz = np.flatnonzero(vol > 0)
    lo_i, hi_i = nz[0], nz[-1]
    p = int(vol.argmax())
    up = dn = p
    acc, target = vol[p], vol.sum() * va_pct / 100
    while acc < target:
        u = vol[up + 1] if up + 1 <= hi_i else -1.0
        d = vol[dn - 1] if dn - 1 >= lo_i else -1.0
        if u < 0 and d < 0:
            break
        if u >= d:
            up += 1; acc += u
        else:
            dn -= 1; acc += d
    return p, dn, up


def _clean(h, l, v):
    h = np.asarray(h, dtype=float); l = np.asarray(l, dtype=float); v = np.asarray(v, dtype=float)
    ok = ~(np.isnan(h) | np.isnan(l) | np.isnan(v)) & (l > 0)
    return h, l, v, ok


def volume_profile_levels(high, low, volume, bin_pct: float = 1.0, va_pct: float = 70.0,
                          bin_size: float | None = None) -> tuple[float, float, float]:
    """
    成交量分佈（Volume Profile）的 POC / VAL / VAH。
    - 價格格：預設對數格，每格 bin_pct%（格線固定，和 rolling_volume_profile 完全一致）；
      給 bin_size 則改用固定元數的格子。
    - POC：成交量最大那一格的中點；VAL / VAH：涵蓋 va_pct% 成交量的價值區下緣 / 上緣。
    資料不足時回傳三個 NaN。
    """
    h, l, v, ok = _clean(high, low, volume)
    h, l, v = h[ok], l[ok], v[ok]
    if len(h) == 0 or v.sum() <= 0:
        return np.nan, np.nan, np.nan
    edges = _vp_edges(l.min(), h.max(), bin_pct, bin_size)
    vol = _vp_matrix(h, l, v, edges).sum(axis=0)
    p, dn, up = _value_area(vol, va_pct)
    return float((edges[p] + edges[p + 1]) / 2), float(edges[dn]), float(edges[up + 1])


def rolling_volume_profile(high, low, volume, lookback: int, bin_pct: float = 1.0,
                           va_pct: float = 70.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    每一天的 POC / VAL / VAH（回看含當天的 lookback 根；不足 lookback 根時用現有的）。
    結果與對每一天呼叫 volume_profile_levels(最近 lookback 根) 相同，但用累加矩陣，快很多（回測用）。
    """
    h, l, v, ok = _clean(high, low, volume)
    n = len(h)
    poc = np.full(n, np.nan); val = poc.copy(); vah = poc.copy()
    if not ok.any():
        return poc, val, vah
    edges = _vp_edges(l[ok].min(), h[ok].max(), bin_pct, None)
    m = np.zeros((n, len(edges) - 1))
    m[ok] = _vp_matrix(h[ok], l[ok], v[ok], edges)
    cum = np.cumsum(m, axis=0)
    win = cum.copy()
    win[lookback:] -= cum[:-lookback]
    vmax = np.maximum(v[ok].max(), 1.0)
    win[np.abs(win) < vmax * 1e-9] = 0.0                       # 累加相減的浮點殘差歸零
    for t in range(n):
        row = win[t]
        if row.sum() <= 0:
            continue
        p, dn, up = _value_area(row, va_pct)
        poc[t] = (edges[p] + edges[p + 1]) / 2; val[t] = edges[dn]; vah[t] = edges[up + 1]
    return poc, val, vah


def poc_condition(close, poc, vah, tol: float = 3.0, allow_above: bool = True):
    """選股103 第 9 條件：|收盤/POC−1| ≤ tol%，或（allow_above 時）POC ≤ 收盤 ≤ VAH。可吃純量或陣列。"""
    close, poc, vah = (np.asarray(x, dtype=float) for x in (close, poc, vah))
    with np.errstate(invalid="ignore", divide="ignore"):
        near = np.abs(close / poc - 1) * 100 <= tol
        above = (close >= poc) & (close <= vah) if allow_above else np.zeros_like(near)
    out = (near | above) & ~np.isnan(poc)
    return bool(out) if out.ndim == 0 else out
