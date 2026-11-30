"""證交所／櫃買行情連不上時，用個股日線補收盤價與成交張數 — 不連網。"""
import numpy as np
import pandas as pd

import services


def _daily(code, last_day="2026-11-30"):
    idx = pd.to_datetime(["2026-11-27", last_day])
    return pd.DataFrame({"close": [100.0, 101.5], "volume": [2_000_000, 3_456_000]}, index=idx)


def test_fills_missing_columns_from_daily_prices():
    df = pd.DataFrame({"代碼": ["2330", "2317"], "名稱": ["甲", "乙"]})
    out, note = services.fill_quotes_from_prices(df, _daily)
    assert list(out["收盤價"]) == [101.5, 101.5] and list(out["成交張數"]) == [3456, 3456]
    assert "補上 2 檔" in note and "2026-11-30" in note


def test_keeps_existing_quotes_and_skips_failures():
    df = pd.DataFrame({"代碼": ["2330", "9999", "2317"], "收盤價": [600.0, np.nan, np.nan],
                       "成交張數": [5000.0, np.nan, np.nan]})

    def price(code):
        if code == "9999":
            raise RuntimeError("FinMind 額度用完")
        return _daily(code)
    calls = []
    out, note = services.fill_quotes_from_prices(df, lambda c: calls.append(c) or price(c))
    assert calls == ["9999", "2317"]                          # 已有行情的不重抓
    assert out.loc[0, "收盤價"] == 600.0 and np.isnan(out.loc[1, "收盤價"]) and out.loc[2, "收盤價"] == 101.5
    assert "補上 1 檔" in note and "1 檔取不到" in note


def test_nothing_to_fill():
    df = pd.DataFrame({"代碼": ["2330"], "收盤價": [600.0], "成交張數": [5000.0]})
    out, note = services.fill_quotes_from_prices(df, _daily)
    assert note is None and out.equals(df)
