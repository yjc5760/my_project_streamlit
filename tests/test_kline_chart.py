"""kline_chart：券商風日K線（K棒＋EMA＋分價量＋成交量）。"""
import numpy as np
import pandas as pd

from kline_chart import THEMES, make_kline_figure, value_area, volume_profile
from conftest import make_ohlcv


def test_volume_profile_conserves_volume():
    df = make_ohlcv(120)
    vp = volume_profile(df, bins=20)
    assert len(vp) == 20
    assert np.isclose(vp["volume"].sum(), df["volume"].sum())


def test_volume_profile_doji_bar():
    df = pd.DataFrame({"high": [10.0, 12.0], "low": [10.0, 8.0], "volume": [100.0, 400.0]})
    vp = volume_profile(df, bins=4)
    assert np.isclose(vp["volume"].sum(), 500.0)


def test_make_kline_figure_basic():
    df = make_ohlcv(200)
    fig = make_kline_figure(df, "測試 0000", months=3)
    kinds = [t.type for t in fig.data]
    assert kinds == ["candlestick", "scatter", "scatter", "bar"]
    shown = fig.data[0].x
    assert len(shown) < len(df)                       # 只顯示最近 3 個月
    vol = fig.data[3].y
    assert np.isclose(vol[-1], df["volume"].iloc[-1] / 1000)   # 股 -> 張
    assert all(s.layer == "below" for s in fig.layout.shapes)   # 分價量在K棒後面
    texts = [a.text for a in fig.layout.annotations]
    v = df[df.index > df.index[-1] - pd.DateOffset(months=3)]
    assert f"←{v.high.max():g}" in texts and f"{v.low.min():g}→" in texts


def test_vol_updown_colors():
    df = make_ohlcv(200)
    fig = make_kline_figure(df, months=3, vol_updown=True)
    colors = set(fig.data[3].marker.color)
    assert colors <= {THEMES["light"]["UP"], THEMES["light"]["DOWN"]}


def test_themes():
    df = make_ohlcv(200)
    assert make_kline_figure(df).layout.plot_bgcolor == "#ffffff"          # 預設白底
    assert make_kline_figure(df, theme="dark").layout.plot_bgcolor == THEMES["dark"]["BG"]


def test_kd_macd_panels():
    from indicators import tw_kd

    df = make_ohlcv(200)
    fig = make_kline_figure(df, months=3, panels=["kd", "macd"])
    names = [t.name for t in fig.data]
    assert names[-5:] == ["K", "D", "OSC", "DIF", "MACD"]
    # KD 用專案共用的 tw_kd，且在完整資料上暖機後才裁切
    k, _ = tw_kd(df["high"], df["low"], df["close"])
    assert np.isclose(fig.data[names.index("K")].y[-1], k.iloc[-1])
    assert fig.layout.height == 640 + 150 * 2
    assert "yaxis4" in fig.layout and "yaxis5" not in fig.layout   # 主圖、量、KD、MACD 共 4 列


def test_bad_panel_rejected():
    import pytest

    with pytest.raises(ValueError):
        make_kline_figure(make_ohlcv(200), panels=["rsi"])


def test_value_area_covers_70pct():
    df = make_ohlcv(120)
    vp = volume_profile(df, bins=32)
    poc, val, vah, dn, up = value_area(vp, 70.0)
    assert val < poc < vah
    inside = vp["volume"].iloc[dn:up + 1].sum()
    assert inside >= 0.7 * vp["volume"].sum()
    assert np.isclose(poc, vp["price"].iloc[vp["volume"].argmax()])
    assert np.isclose(val, vp["price"].iloc[dn] - vp["h"].iloc[dn] / 2)
    assert np.isclose(vah, vp["price"].iloc[up] + vp["h"].iloc[up] / 2)


def test_kline_value_area_marked():
    df = make_ohlcv(200)
    fig = make_kline_figure(df, months=3)
    texts = [a.text for a in fig.layout.annotations]
    assert any(t.startswith("VAH ") for t in texts) and any(t.startswith("VAL ") for t in texts)
    assert "VAH" in fig.layout.title.text and "POC" in fig.layout.title.text
    off = make_kline_figure(df, months=3, show_value_area=False)
    assert not any(a.text.startswith("VA") for a in off.layout.annotations)
    assert len(off.layout.shapes) < len(fig.layout.shapes)
