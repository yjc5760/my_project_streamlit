"""動能分數（momentum_score）：四個條件、只用 before 以前的資料、排序取檔。"""
import numpy as np
import pandas as pd

import momentum_score as ms
from tests.conftest import make_ohlcv


def test_stair_i_matches_stock_analyzer():
    from stock_analyzer import TaiwanStockAnalyzer
    for seed in range(4):
        df = make_ohlcv(n=205, seed=seed)
        a = TaiwanStockAnalyzer("2330", price_data=df)
        a.calculate_indicators()
        a.calculate_signals()
        assert np.array_equal(np.nan_to_num(a.indicators["I_value"], nan=9), np.nan_to_num(ms.stair_i(df["close"]), nan=9))


def test_strong_uptrend_scores_four_and_downtrend_low():
    up = make_ohlcv(n=205, seed=1, trend=1.2)
    f = ms.momentum_features(up)
    assert f["動能分數"] == sum(f[k] for k in ms.FLAGS)
    assert f["鈍化"] and f["多頭排列"] and f["突破價值區"]
    down = make_ohlcv(n=205, seed=1, trend=-0.4)            # 100 → 約 20，價格維持為正
    g = ms.momentum_features(down)
    assert not g["鈍化"] and not g["多頭排列"] and not g["突破價值區"]


def test_only_uses_data_before_cutoff():
    df = make_ohlcv(n=205, seed=3)
    cut = df.index[150]
    f1 = ms.momentum_features(df, cut)
    changed = df.copy()
    changed.iloc[150:, :4] *= 3                                  # 竄改 cut 當天以後的價格
    assert ms.momentum_features(changed, cut) == f1
    assert ms.momentum_features(df.iloc[:150]) == f1             # 等同只給 cut 以前的日線


def test_insufficient_data_and_capitalized_columns():
    assert ms.momentum_features(make_ohlcv(n=50)) == {}
    df = make_ohlcv(n=205, seed=2)
    cap = df.rename(columns=str.capitalize)
    assert ms.momentum_features(cap) == ms.momentum_features(df)


def test_stall_window():
    k = np.full(120, 50.0)
    k[30:33] = 85                                                # 結束在 60 日窗之前
    assert not ms._stalled_recently(k)
    k[100:103] = 85
    assert ms._stalled_recently(k)
    k2 = np.full(120, 50.0)
    k2[-3:] = 85                                                 # 進行中的鈍化也算
    assert ms._stalled_recently(k2)
    k2[-1] = 50
    assert not ms._stalled_recently(k2)                          # 只連 2 天


def test_add_momentum_and_pick():
    view = pd.DataFrame({"排名": [1, 2, 3, 4], "代碼": ["1101", "1102", "1103", "9999"], "名稱": list("ABCD")})
    hist = {"1101": make_ohlcv(n=205, seed=1, trend=-0.4), "1102": make_ohlcv(n=205, seed=1, trend=1.2),
            "1103": make_ohlcv(n=205, seed=1, trend=1.2)}

    def price_fn(code):
        if code not in hist:
            raise RuntimeError("抓不到")
        return hist[code]
    out = ms.add_momentum(view, price_fn, pd.Timestamp("2030-01-01"))
    assert np.isnan(out.loc[3, "動能分數"]) and pd.isna(out.loc[3, "鈍化"])
    assert set(out.loc[1, ms.FLAGS]) <= {"✓", ""}
    picked = ms.pick_by_momentum(out, 2)
    assert list(picked["代碼"]) == ["1102", "1103"]              # 同分依原排名
    assert list(picked["動能排名"]) == [1, 2]
    assert len(ms.pick_by_momentum(out, 10)) == 4                # 抓不到的排最後但不剔除
    assert ms.pick_by_momentum(out.iloc[0:0], 3).empty
