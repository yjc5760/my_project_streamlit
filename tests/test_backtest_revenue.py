"""月營收／四條件選股回測：換股日、季報公告延遲、端到端（假資料、不連網）。"""
import numpy as np
import pandas as pd
import pytest

import backtest_103 as bt
import backtest_revenue as br
import revenue_screener as rs
from tests.conftest import make_ohlcv

GROW = {"2330": 1.30, "6488": 1.30, "1101": 1.00}          # 年成長率：1101 持平 → 不入選


def _rev(code, y, m):
    return 1e8 * GROW[code] ** (y - 2013) * (1 + 0.01 * m)


def _write_mops(folder, y0=2014, y1=2018):
    folder.mkdir(parents=True)
    for y in range(y0, y1 + 1):
        for m in range(1, 13):
            rows = [{"code": c, "name": f"股{c}", "revenue": _rev(c, y, m), "rev_prev_month": np.nan,
                     "rev_last_year": _rev(c, y - 1, m), "mom": 1.0,
                     "yoy": (_rev(c, y, m) / _rev(c, y - 1, m) - 1) * 100, "market": "上市"} for c in GROW]
            df = pd.DataFrame(rows)
            df["ym"] = y * 100 + m
            df.to_pickle(folder / f"{y * 100 + m}.pkl")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(br, "MOPS_DIR", tmp_path / "mops")
    monkeypatch.setattr(br, "OCF_DIR", tmp_path / "ocf")
    monkeypatch.setattr(br, "OUT", tmp_path / "out")
    import market_regime
    monkeypatch.setattr(market_regime, "TAIEX_FILE", tmp_path / "taiex.csv")
    prices = tmp_path / "prices"
    prices.mkdir()
    monkeypatch.setattr(bt, "PRICES_YAHOO", prices)
    for i, code in enumerate(["2330", "6488", "1101", "9999"]):
        df = make_ohlcv(n=760, start="2016-06-01", seed=40 + i, trend=0.25)
        df["adj_close"] = df["close"]
        df.rename_axis("date").reset_index().to_csv(prices / f"{code}.csv.gz", index=False)
    _write_mops(tmp_path / "mops")
    (tmp_path / "ocf").mkdir()
    q = pd.date_range("2015-03-31", "2018-12-31", freq="QE")
    for code, slope in (("2330", 1.0), ("6488", -1.0)):        # 年初至今累計：2330 逐年變多、6488 逐年變少
        val = [(1e8 + slope * 1e7 * (d.year - 2015)) * d.quarter for d in q]
        pd.DataFrame({"date": q, "value": val}).to_csv(tmp_path / "ocf" / f"{code}.csv", index=False)
    return tmp_path


def test_rebalance_date_and_ocf_deadlines():
    cal = pd.bdate_range("2019-01-01", "2019-12-31")
    assert br.rebalance_date(201901, cal) == pd.Timestamp("2019-02-11")      # 2/11 是週一
    assert br.rebalance_date(201907, cal) == pd.Timestamp("2019-08-12")      # 8/11 週日 → 8/12
    assert br.rebalance_date(201912, cal) is None
    cum = pd.Series([1, 2, 3, 4.0], index=pd.to_datetime(["2018-03-31", "2018-06-30", "2018-09-30", "2018-12-31"]))
    assert list(br.ocf_asof(cum, pd.Timestamp("2019-03-11"))) == [1, 2, 3]   # 年報 3/31 才到期
    assert list(br.ocf_asof(cum, pd.Timestamp("2018-08-14"))) == [1]         # Q2 8/14 當天還不算
    assert list(br.ocf_asof(cum, pd.Timestamp("2019-04-11"))) == [1, 2, 3, 4]


def test_offline_mops_restores(env):
    orig = rs.fetch_mops_month
    with br.offline_mops():
        assert rs.fetch_mops_month is br.load_mops
        assert len(rs.fetch_mops_month(2018, 5)) == 3
    assert rs.fetch_mops_month is orig


def test_run_end_to_end(env):
    s = br.run(201801, 201812)
    M = pd.read_csv(env / "out" / "monthly.csv")
    P = pd.read_csv(env / "out" / "picks.csv", dtype={"代碼": str})
    assert s["換股次數"] == len(M) - 1 == 11                              # 最後一個月沒有下次換股日
    assert set(P["代碼"]) == {"2330", "6488"}                              # 1101 營收持平不入選；9999 不在彙總表
    assert M["月營收選股｜檔數"].iloc[0] == 2
    jan = P[P["資料月份"] == 201801]
    assert not jan["＋②營收不減速"].any()                                   # 1 月只有一個月年增率 → ② 不通過（同實際選股）
    mar = P[P["資料月份"] == 201803]
    assert mar["＋②營收不減速"].all()
    # 第 ④ 關：只有現金流逐年增加的 2330 能過
    assert set(P.loc[P["四條件（②③④）"], "代碼"]) == {"2330"}
    assert not P.loc[P["代碼"] == "6488", "四條件（②③④）"].any()
    # 第一個月的報酬：等權持有兩檔到下次換股日開盤，扣買進成本
    panel = br.load_panel()
    R, R2 = pd.Timestamp(M["換股日"].iloc[0]), pd.Timestamp(M["換股日"].iloc[1])
    exp = np.mean([panel["ao"].loc[R2, c] / panel["ao"].loc[R, c] - 1 for c in ("2330", "6488")]) - br.COST_BUY
    assert M["月營收選股｜報酬(%)"].iloc[0] == pytest.approx(exp * 100)
    bench = np.mean([panel["ao"].loc[R2, c] / panel["ao"].loc[R, c] - 1 for c in ("2330", "6488", "1101", "9999")])
    assert M["基準報酬(%)"].iloc[0] == pytest.approx(bench * 100)
    # 第二個月持股不變 → 不扣成本
    R3 = pd.Timestamp(M["換股日"].iloc[2])
    exp2 = np.mean([panel["ao"].loc[R3, c] / panel["ao"].loc[R2, c] - 1 for c in ("2330", "6488")])
    assert M["月營收選股｜報酬(%)"].iloc[1] == pytest.approx(exp2 * 100)
    assert {"月調倉", "逐年報酬(%)", "固定持有", "大盤狀態", "穩健性"} <= set(s)
    assert P[br.RANKED[0]].sum() == P[P["可交易"]].groupby("資料月份").size().clip(upper=br.TOP_N).sum()
    assert s["月調倉"]["月營收選股"]["有持股月數"] == 11


def test_candidate_codes(env):
    codes = br.candidate_codes(201801)
    assert set(codes) <= {"2330", "6488"} and codes


def test_simulate_positions_matches_run(env):
    """每月換股、不停損的模擬，必須和 run() 的月報酬逐月相同。"""
    br.run(201801, 201812)
    M = pd.read_csv(env / "out" / "monthly.csv")
    P = pd.read_csv(env / "out" / "picks.csv", dtype={"代碼": str})
    panel = br.load_panel()
    lv = br.RANKED[1]
    coh = [list(P.loc[(P["資料月份"] == ym) & P[lv], "代碼"]) for ym in M["資料月份"]]
    d = br.simulate_positions(panel, list(M["換股日"]), coh, 1, None)
    assert np.allclose(d["淨報酬"] * 100, M[f"{lv}｜報酬(%)"].iloc[:-1])


def _toy_panel():
    cal = pd.bdate_range("2025-01-01", periods=6)
    ao = pd.DataFrame({"A": [100, 100, 100, 80, 80, 80.0], "B": [10, 11, 12, 13, 14, 15.0]}, index=cal)
    ac = pd.DataFrame({"A": [100, 100, 85, 80, 80, 80.0], "B": [10, 11, 12, 13, 14, 15.0]}, index=cal)
    return {"ao": ao, "ac": ac}, cal


def test_simulate_positions_stop_and_overlap():
    panel, cal = _toy_panel()
    Rs = [cal[0], cal[3], cal[5]]                                       # 兩期：0→3、3→5
    # A 第 2 天收盤 85 跌破 90（停損 10%）→ 第 3 天開盤 80 賣出；之後持現金
    d = br.simulate_positions(panel, Rs, [["A"], ["A"]], hold=1, stop=0.10)
    assert d["毛報酬"].iloc[0] == pytest.approx(80 / 100 - 1)
    assert d["賣出換手"].iloc[0] == pytest.approx(1.0)                  # 停損賣出
    assert d["毛報酬"].iloc[1] == pytest.approx(0.0)                    # 第二期重新買進 A：80→80
    # 持有 2 個月：第一期只有一批（占 1/2），第二期兩批各 1/2
    d2 = br.simulate_positions(panel, Rs, [["B"], ["B"]], hold=2)
    assert d2["毛報酬"].iloc[0] == pytest.approx(0.5 * (13 / 10 - 1))
    assert d2["毛報酬"].iloc[1] == pytest.approx(13 / 13 * 0 + (15 / 13 - 1))
    assert d2["買進換手"].iloc[1] == pytest.approx(0.5)                 # 第二批買進 1/2


def test_buffer_cohorts_keeps_until_out_of_band():
    rows = []
    for ym, order in ((201801, "ABCD"), (201802, "CDEB"), (201803, "EFGH")):
        for k, c in enumerate(order):
            rows.append({"資料月份": ym, "代碼": c, "可交易": True, "均量20(張)": 1000.0, "最弱月超越前高(%)": 10.0 - k})
    P = pd.DataFrame(rows)
    out = br.buffer_cohorts(P, [201801, 201802, 201803], top_n=2, keep_rank=4)
    assert out[0] == ["A", "B"]
    assert out[1] == ["B", "C"]                                          # B 排第 4 仍在前 4 → 續抱；A 跌出名單 → 換 C
    assert out[2] == ["E", "F"]                                          # B、C 都不在名單 → 全換
