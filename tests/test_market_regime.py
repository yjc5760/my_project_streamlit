"""大盤濾網：狀態判斷、等權指數、回測分組。"""
import numpy as np
import pandas as pd

import backtest_103 as bt
import market_regime as mr
from local_screener import Screen103Params
from tests.conftest import make_ohlcv


def _series(values, start="2024-01-01"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


def test_regimes_bull_bear_and_warmup():
    up = _series(np.linspace(100, 200, 260))
    R = mr.regimes(up)
    assert R["state"].iloc[:59].isna().all()                    # 季線暖機不足 → 沒有狀態
    assert R["above_ma200"].iloc[:199].isna().all()
    assert R["state"].iloc[-1] == "多頭" and R["above_ma60"].iloc[-1] == 1 and R["ret20_up"].iloc[-1] == 1
    down = _series(np.linspace(200, 100, 260))
    Rd = mr.regimes(down)
    assert Rd["state"].iloc[-1] == "空頭" and Rd["ma20_gt_ma60"].iloc[-1] == 0 and Rd["above_ma200"].iloc[-1] == 0


def test_regimes_sideways_mixed_is_consolidation():
    # 長期下跌後急拉：收盤已站上季線，但月線還在季線下 → 盤整
    v = list(np.linspace(200, 100, 120)) + list(np.linspace(100, 160, 8))
    R = mr.regimes(_series(v))
    last = R.iloc[-1]
    assert last["close"] > last["ma60"] and last["ma20"] < last["ma60"]
    assert last["state"] == "盤整"


def test_regimes_use_only_past_data():
    """改動第 t 天之後的價格，不影響第 t 天以前的狀態（沒有偷看未來）。"""
    rng = np.random.default_rng(0)
    a = _series(100 * np.cumprod(1 + rng.normal(0, 0.01, 300)))
    b = a.copy()
    b.iloc[250:] *= 0.5
    Ra, Rb = mr.regimes(a), mr.regimes(b)
    pd.testing.assert_frame_equal(Ra.iloc[:250], Rb.iloc[:250])


def test_equal_weight_index_and_taiex_io(tmp_path):
    idx = mr.equal_weight_index(_series([np.nan, 0.1, -0.5]))
    assert list(idx.round(6)) == [100.0, 110.0, 55.0]
    assert mr.load_taiex(tmp_path / "none.csv") is None
    f = tmp_path / "taiex.csv"
    pd.DataFrame({"date": ["2024-01-03", "2024-01-02"], "close": [17000.5, 16900.0]}).to_csv(f, index=False)
    s = mr.load_taiex(f)
    assert list(s.index.strftime("%Y-%m-%d")) == ["2024-01-02", "2024-01-03"] and s.iloc[-1] == 17000.5


def test_current_state():
    st = mr.current_state(_series(np.linspace(100, 200, 100)))
    assert st["狀態"] == "多頭" and st["大盤在季線上"] is True and st["大盤在年線上"] is None


def test_regime_compare_groups_partition_trades():
    dates = pd.bdate_range("2024-01-01", periods=300)
    close = pd.Series(np.r_[np.linspace(100, 150, 150), np.linspace(150, 90, 150)], index=dates)
    R = mr.regimes(close)
    rng = np.random.default_rng(1)
    sig = dates[rng.choice(np.arange(70, 280), 60, replace=False)]
    T = pd.DataFrame({"訊號日": sig, "進場日": sig + pd.offsets.BDay(1),
                      "持有10日(%)": rng.normal(0, 5, 60), "持有20日(%)": rng.normal(0, 7, 60),
                      "停損8%＋持有20日": rng.normal(0, 6, 60), "停損8%＋持有20日_天數": 20})
    B = pd.DataFrame({"b10": 0.01, "b20": 0.02}, index=dates)
    res = bt.regime_compare(T, B, R)
    assert res["全部"]["筆數"] == 60
    for d in res["濾網"].values():
        assert d["符合"]["筆數"] + d["不符合"]["筆數"] <= 60
    assert res["濾網"]["大盤在季線上"]["符合"]["筆數"] + res["濾網"]["大盤在季線上"]["不符合"]["筆數"] == 60
    assert sum(v["筆數"] for v in res["大盤狀態"].values()) == 60
    assert res["全部"]["10日超額平均(%)"] == round(float((T["持有10日(%)"] / 100 - 0.01).mean() * 100), 2)
    assert res["大盤狀態"]["多頭"]["同狀態全市場10日平均(%)"] == 1.0


def test_run_writes_regime_outputs(tmp_path, monkeypatch):
    prices = tmp_path / "prices_yahoo"
    prices.mkdir()
    monkeypatch.setattr(bt, "PRICES_YAHOO", prices)
    monkeypatch.setattr(bt, "CACHE", tmp_path)
    monkeypatch.setattr(bt, "OUT", tmp_path / "out")
    taiex = tmp_path / "taiex.csv"
    monkeypatch.setattr(mr, "TAIEX_FILE", taiex)
    for i, code in enumerate(["1101", "2330", "3008"]):
        df = make_ohlcv(n=320, start="2025-01-02", seed=20 + i, trend=0.05)
        df["adj_close"] = df["close"]
        df.rename_axis("date").reset_index().to_csv(prices / f"{code}.csv.gz", index=False)
    p = Screen103Params(vol_min=0, red_k_min=0.0, ma60_dev_min=-50, ma60_dev_max=50, wk_max=100,
                        require_wk_up=False, require_ma20_lt_ma60=False, require_dk_gt_dd=False, vol_ratio=0.8)
    s = bt.run("2025-01-01", None, "yahoo", tag="_a", p=p, workers=1)
    assert list(s["大盤濾網"]) == [bt.EW_INDEX]                      # 沒有加權指數檔 → 只有等權指數
    T = pd.read_csv(tmp_path / "out" / "yahoo_a" / "trades.csv")
    assert {"大盤狀態", "大盤在季線上"} <= set(T.columns) and (T["大盤指數"] == bt.EW_INDEX).all()
    assert (tmp_path / "out" / "yahoo_a" / "bench.csv").exists()
    pt = pd.read_csv(tmp_path / "out" / "yahoo_a" / "poc_trades.csv")      # 訊號少的 POC 版本逐筆
    assert {"版本", "r20", "b20"} <= set(pt.columns) and "103 原始 8 條件" in set(pt["版本"])
    assert "逐年20日超額平均(%)" in s["POC 比較"]["103 原始 8 條件"]
    # 有加權指數 → 排第一個，trades.csv 的大盤狀態改用加權指數
    d = pd.bdate_range("2024-06-01", "2026-06-30")
    pd.DataFrame({"date": d, "close": np.linspace(15000, 20000, len(d))}).to_csv(taiex, index=False)
    s2 = bt.run("2025-01-01", None, "yahoo", tag="_b", p=p, workers=1)
    assert list(s2["大盤濾網"]) == [bt.TAIEX_INDEX, bt.EW_INDEX]
    T2 = pd.read_csv(tmp_path / "out" / "yahoo_b" / "trades.csv")
    assert (T2["大盤指數"] == bt.TAIEX_INDEX).all() and set(T2["大盤狀態"].dropna()) == {"多頭"}
    m = pd.read_csv(tmp_path / "out" / "yahoo_b" / "market_index.csv")
    assert list(m.columns) == ["date", bt.TAIEX_INDEX, bt.EW_INDEX]
