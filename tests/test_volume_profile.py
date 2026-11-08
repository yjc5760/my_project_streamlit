"""成交量分佈 POC / 價值區，以及選股103 第 9 條件（POC 加篩）。"""
import numpy as np
import pandas as pd
import pytest

from indicators import volume_profile_levels
from local_screener import Screen103Params, evaluate_103


def _bars(vol_by_price: dict):
    """每根K棒 high == low == 該價格格中點，量全部落在該格。"""
    prices = [k + 0.5 for k in vol_by_price]
    vols = list(vol_by_price.values())
    return prices, prices, vols


def test_poc_and_value_area_hand_example():
    # 49～56 元各格成交量；POC = 53 元那格。逐步擴張：52 → 54 → 51 → 50，累計 73/91 ≥ 70%
    h, l, v = _bars({49: 2, 50: 11, 51: 12, 52: 16, 53: 20, 54: 14, 55: 10, 56: 6})
    poc, val, vah = volume_profile_levels(h, l, v, bin_size=1.0)
    assert poc == pytest.approx(53.5)
    assert val == pytest.approx(50.0)
    assert vah == pytest.approx(55.0)


def test_volume_spread_evenly_between_low_and_high():
    # 一根 10～12 元、量 100 → 兩格各 50；另一根全落在 11～12 → POC 在 11～12
    poc, val, vah = volume_profile_levels([12, 11.5], [10, 11.5], [100, 10], bin_size=1.0)
    assert poc == pytest.approx(11.5)


def test_empty_or_zero_volume_returns_nan():
    assert all(np.isnan(x) for x in volume_profile_levels([], [], []))
    assert all(np.isnan(x) for x in volume_profile_levels([10], [9], [0]))


def _daily(closes, vols):
    idx = pd.bdate_range("2025-01-01", periods=len(closes))
    c = pd.Series(closes, idx, dtype=float)
    return pd.DataFrame({"open": c, "high": c * 1.005, "low": c * 0.995, "close": c,
                         "volume": pd.Series(vols, idx, dtype=float)})


def test_c9_near_poc_and_filter_switch():
    # 前 140 天在 50 元附近大量換手，最後一天收 51 → 距 POC 約 2%，符合
    closes = [50.0] * 140 + [51.0]
    d = _daily(closes, [1_000_000] * 141)
    out = evaluate_103(d, Screen103Params(poc_lookback=125))
    assert out["poc"] == pytest.approx(50, rel=0.01)
    assert out["c9_poc"] is True


def test_c9_far_below_poc_fails_and_only_counts_when_enabled():
    # 大量換手在 50 元，最後收 40（遠低於 POC、也不在價值區內）
    closes = [50.0] * 140 + [40.0]
    d = _daily(closes, [1_000_000] * 141)
    p_off = Screen103Params(poc_lookback=125, require_wk_up=False, require_ma20_lt_ma60=False,
                            require_dk_gt_dd=False, ma60_dev_min=-100, ma60_dev_max=100, wk_max=100)
    out = evaluate_103(d, p_off)
    assert out["c9_poc"] is False
    assert out["match"] is True                       # 未開啟 POC 加篩 → 不影響結果
    p_on = Screen103Params(**{**p_off.__dict__, "poc_filter": True})
    assert evaluate_103(d, p_on)["match"] is False


def test_c9_inside_value_area_above_poc():
    # POC 在 50，價值區上緣約 52.5；收 52.2（距 POC 約 4%，超出 ±3%）→ 只有「價值區內且 ≥ POC」才算
    closes = [50.0] * 80 + list(np.linspace(50, 56, 60)) + [52.2]
    d = _daily(closes, [1_000_000] * 141)
    out = evaluate_103(d, Screen103Params())
    assert out["poc"] == pytest.approx(50, rel=0.01)
    assert out["poc_dist"] > 3 and out["vah"] >= 52.2
    assert evaluate_103(d, Screen103Params(poc_allow_above=True))["c9_poc"] is True
    assert evaluate_103(d, Screen103Params(poc_allow_above=False))["c9_poc"] is False


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_rolling_matches_single_window(seed):
    """回測用的逐日滾動計算，必須和選股時對單一視窗的計算完全一致。"""
    from indicators import rolling_volume_profile
    from tests.conftest import make_ohlcv
    df = make_ohlcv(n=300, start="2025-01-02", seed=seed, trend=0.05)
    N = 125
    poc, val, vah = rolling_volume_profile(df["high"], df["low"], df["volume"], N)
    for t in (0, 30, 124, 125, 200, 299):
        w = df.iloc[max(0, t - N + 1): t + 1]
        exp = volume_profile_levels(w["high"], w["low"], w["volume"])
        assert (poc[t], val[t], vah[t]) == pytest.approx(exp, rel=1e-12), (seed, t)
