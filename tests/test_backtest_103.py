"""我的選股103 回測：逐日向量化的條件必須和實際選股用的 evaluate_103 完全一致。"""
import numpy as np
import pandas as pd
import pytest

import backtest_103 as bt
from local_screener import Screen103Params, evaluate_103
from tests.conftest import make_ohlcv


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_conditions_match_evaluate_103(seed):
    df = make_ohlcv(n=260, start="2025-01-02", seed=seed, trend=0.05)
    p = Screen103Params()
    cond = bt.conditions_103(df, p)
    for t in (70, 101, 150, 199, 259):                       # 隨機挑幾天，含週中與週五
        ev = evaluate_103(df.iloc[: t + 1], p, check_vol_up=True)
        row = cond.iloc[t]
        for k in ("ma60_dev", "day_k", "day_d", "week_k", "week_k_prev"):
            assert row[k] == pytest.approx(ev[k], abs=1e-9), (seed, t, k)
        for k in ("c3_ma60_dev", "c4_week_k", "c5_week_k_up", "c6_ma20_lt_ma60", "c7_dk_gt_dd", "c8_vol_up",
                  "c9_poc"):
            assert bool(row[k]) == ev[k], (seed, t, k)
        for k in ("poc", "val", "vah", "poc_dist"):
            assert row[k] == pytest.approx(ev[k], rel=1e-12), (seed, t, k)


def test_poc_filter_only_affects_signal_when_enabled():
    df = make_ohlcv(n=260, start="2025-01-02", seed=5, trend=0.05)
    off = bt.conditions_103(df, Screen103Params())
    on = bt.conditions_103(df, Screen103Params(poc_filter=True))
    assert (off["c9_poc"] == on["c9_poc"]).all()
    assert (on["signal"] == (off["signal"] & off["c9_poc"])).all()
    v = bt.poc_versions(off)
    assert (v["103 + POC"] == (v["103 原始 8 條件"] & v["POC 單獨"])).all()
    assert not (v["POC + 103 核心 + POC在低檔"] & ~v["POC + 103 核心"]).any()


def test_red_k_and_volume_conditions():
    df = make_ohlcv(n=80, seed=4)
    df.iloc[-1, df.columns.get_loc("open")] = df["close"].iloc[-2]
    df.iloc[-1, df.columns.get_loc("close")] = df["close"].iloc[-2] * 1.05      # 紅K 5%
    df.iloc[-1, df.columns.get_loc("volume")] = df["volume"].iloc[-2] * 2        # 量增 2 倍
    c = bt.conditions_103(df, Screen103Params(vol_min=0)).iloc[-1]
    assert c["red_k"] == pytest.approx(5.0) and c["c1_red_k"] and c["c8_vol_up"] and c["c2_volume"]


def test_simulate_rule_stop_and_take_profit():
    idx = pd.bdate_range("2026-01-05", periods=6)
    adj = pd.DataFrame({"open": [100, 100, 99, 95, 96, 97], "high": [101, 103, 100, 96, 97, 120],
                        "low": [99, 98, 91, 94, 95, 96], "close": [100, 101, 93, 95, 96, 118]}, index=idx)
    r, i, why = bt.simulate_rule(adj, 1, stop=8, tp=None, hold=5)              # 第 2 根低點 91 → 停損 92
    assert why == "停損" and i == 2 and r == pytest.approx(92 / 100 - 1 - bt.COST)
    r, i, why = bt.simulate_rule(adj, 1, stop=None, tp=2, hold=5)              # 進場當天高點 103 → 停利 102
    assert why == "停利" and i == 1 and r == pytest.approx(0.02 - bt.COST)
    assert bt.simulate_rule(adj, 1, None, None, 10) is None                    # 資料不足


def test_adjusted_prices():
    idx = pd.bdate_range("2026-01-05", periods=4)
    raw = pd.DataFrame({"open": [100, 100, 97, 98], "high": [101, 101, 98, 99], "low": [99, 99, 96, 97],
                        "close": [100, 100, 97, 98], "volume": 1}, index=idx)
    adj = bt.adjusted(raw, pd.DataFrame({"date": [idx[2]], "factor": [0.97]}))
    assert adj["close"].tolist() == pytest.approx([97, 97, 97, 98])


def _yahoo_raw():
    """模擬 yf.download(group_by='ticker') 的 MultiIndex 結果（2 檔，其中 9999.TW 全是空值）。"""
    idx = pd.DatetimeIndex(["2026-07-08", "2026-07-09", "2026-07-10"], name="Date")
    cols = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
    a = pd.DataFrame([[810, 820, 800, 810, 806.08, 1e6], [806, 830, 800, 820, 820, 2e6],
                      [820, 825, 815, 822, 822, 1.5e6]], index=idx, columns=cols)
    b = pd.DataFrame(np.nan, index=idx, columns=cols)
    return pd.concat({"3167.TWO": a, "9999.TW": b}, axis=1)


def test_yahoo_frame_and_adjust():
    raw = _yahoo_raw()
    df = bt._yahoo_frame(raw, "3167.TWO")
    assert list(df.columns) == ["open", "high", "low", "close", "adj_close", "volume"] and len(df) == 3
    assert bt._yahoo_frame(raw, "9999.TW") is None            # 全空值 → 視為沒有資料
    assert bt._yahoo_frame(raw, "1234.TW") is None            # 不在結果裡
    adj = bt.adjusted_yahoo(df)
    assert adj["close"].iloc[0] == pytest.approx(806.08)      # 除息前一天被調整
    assert adj["open"].iloc[0] == pytest.approx(810 * 806.08 / 810)
    assert adj["close"].iloc[-1] == 822                        # 最新價格不變


def test_compare_sources(tmp_path, monkeypatch):
    fm, yh = tmp_path / "fm", tmp_path / "yh"
    fm.mkdir(); yh.mkdir()
    monkeypatch.setattr(bt, "PRICES", fm)
    monkeypatch.setattr(bt, "PRICES_YAHOO", yh)
    idx = pd.bdate_range("2026-01-05", periods=30)
    base = pd.DataFrame({"date": idx, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
                         "volume": 6_000_000.0})
    base.to_csv(fm / "2330.csv.gz", index=False)
    y = base.copy(); y["adj_close"] = 100.0
    y.loc[3, "close"] = 103.0                                   # 一天收盤差 3%
    y.loc[5, "volume"] = 4_000_000.0                            # 一天成交量跨過 5000 張門檻
    y.drop(index=[7]).to_csv(yh / "2330.csv.gz", index=False)   # Yahoo 少一天
    r = bt.compare_sources().iloc[0]
    assert r["重疊天數"] == 29 and r["Yahoo缺的天數"] == 1
    assert r["收盤差>0.5%的天數比例(%)"] == pytest.approx(100 / 29, abs=0.01)
    assert r["張數≥5000判斷不一致天數"] == 1

def test_yahoo_taint_marks_window_around_bad_jump():
    import numpy as np
    import pandas as pd
    from backtest_103 import yahoo_taint
    px = pd.Series(np.full(300, 100.0))
    px.iloc[2] = 150.0                      # 上市初期（前 5 日）不算
    px.iloc[3:] = 100.0
    px.iloc[150:] = 75.0                    # 單日 -25%：超過漲跌幅限制
    t = yahoo_taint(px, days=60)
    assert not t[:89].any()
    assert t[90:211].all()
    assert not t[211:].any()


def test_run_parallel_matches_serial(tmp_path, monkeypatch):
    """run(workers=2)（多行程）與 workers=1 的 summary、trades 必須完全相同。"""
    import json
    prices = tmp_path / "prices_yahoo"
    prices.mkdir()
    monkeypatch.setattr(bt, "PRICES_YAHOO", prices)
    monkeypatch.setattr(bt, "CACHE", tmp_path)
    monkeypatch.setattr(bt, "OUT", tmp_path / "out")
    import market_regime
    monkeypatch.setattr(market_regime, "TAIEX_FILE", tmp_path / "taiex.csv")   # 不受本機有沒有抓加權指數影響
    for i, code in enumerate(["1101", "2330", "3008", "6488"]):
        df = make_ohlcv(n=320, start="2025-01-02", seed=10 + i, trend=0.05)
        df["adj_close"] = df["close"]
        df.rename_axis("date").reset_index().to_csv(prices / f"{code}.csv.gz", index=False)
    (prices / "9999.csv.gz").write_bytes(b"")                    # 沒有資料的標記檔：略過
    p = Screen103Params(vol_min=0, red_k_min=0.0, ma60_dev_min=-50, ma60_dev_max=50, wk_max=100,
                        require_wk_up=False, require_ma20_lt_ma60=False, require_dk_gt_dd=False, vol_ratio=0.8)
    s1 = bt.run("2025-01-01", None, "yahoo", tag="_w1", p=p, workers=1)
    s2 = bt.run("2025-01-01", None, "yahoo", tag="_w2", p=p, workers=2)
    assert s1["股票池"] == 4 and s1["可交易筆數"] > 20
    assert json.dumps(s1, ensure_ascii=False, default=str) == json.dumps(s2, ensure_ascii=False, default=str)
    out = tmp_path / "out"
    assert (out / "yahoo_w1" / "trades.csv").read_bytes() == (out / "yahoo_w2" / "trades.csv").read_bytes()


def test_trade_path_compounds_to_trade_return():
    """每日報酬連乘 ≈ 該筆交易報酬（成本在進場日扣，誤差只有成本×報酬的二階項）。"""
    df = make_ohlcv(n=60, seed=4)
    o, c = df["open"].to_numpy(), df["close"].to_numpy()
    e, x = 10, 19
    r = bt.trade_path(o, c, e, x)
    assert len(r) == 10
    assert np.prod(1 + r) - 1 == pytest.approx(c[x] / o[e] - 1 - bt.COST, abs=2e-3)
    stop = o[e] * 0.92                                              # 停損出場價
    r2 = bt.trade_path(o, c, e, 14, exit_px=stop)
    assert np.prod(1 + r2) - 1 == pytest.approx(0.92 - 1 - bt.COST, abs=2e-3)


def test_portfolio_equal_weight_daily():
    """兩筆重疊的交易：重疊的日子取平均；沒有部位的日子報酬 0。"""
    cal = pd.bdate_range("2025-01-01", periods=10)
    paths = {"持有10日": [(cal[0:3].to_numpy(), np.array([0.10, 0.0, 0.0])),
                          (cal[1:3].to_numpy(), np.array([0.20, -0.10])),
                          (cal[6:7].to_numpy(), np.array([0.05]))]}
    T = pd.DataFrame(index=[0, 1, 2])
    eq = bt.equity_curve(T, "持有10日", paths, cal)
    daily = eq.pct_change().fillna(eq.iloc[0] - 1)
    assert list(daily.round(6)) == [0.10, 0.10, -0.05, 0.0, 0.0, 0.0, 0.05]
    pf = bt.portfolio(T, "持有10日", paths, cal)
    assert pf["有持股的天數比例(%)"] == round(4 / 7 * 100, 1) and pf["平均同時持股數"] == round(6 / 4, 1)
    assert bt.portfolio(T.loc[[2]], "持有10日", paths, cal)["平均同時持股數"] == 1.0
    eq2 = bt.equity_curve(T, "持有10日", paths, cal, slots=4)          # 每筆 1/4 資金
    d2 = eq2.pct_change().fillna(eq2.iloc[0] - 1)
    assert list(d2.round(6)) == [0.025, 0.05, -0.025, 0.0, 0.0, 0.0, 0.0125]
