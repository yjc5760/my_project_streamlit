"""第 6 項：共用篩選規則（Streamlit 與 MCP 共用）。"""
import pandas as pd
import pytest

import scrape_utils
import services
from scrape_utils import ScrapeError


@pytest.mark.parametrize("code, ok", [("2330", True), ("0050", False), ("00878", False),
                                       ("2330A", False), (" 1101 ", True)])
def test_is_common_stock(code, ok):
    assert services.is_common_stock(code) is ok


def _rank_df():
    return pd.DataFrame({
        "Rank": [3, 1, 2, 4, 5],
        "Stock Symbol": ["2317", "2330", "0050", "2454", "9999"],
        "Stock Name": ["鴻海", "台積電", "元大50", "聯發科", "假"],
        "Price": ["200", "1000", "150", "20", "80"],          # 聯發科 20 元：低於股價門檻
        "Change Percent": ["5.1", "3.2", "2.5", "9", "4"],
        "Estimated Volume": [10000, 4000, 99999, 50000, 7000],
    })


def fake_analyze(code):
    if code == "9999":
        return {"status": "error", "error_type": "no_data", "message": "查無"}
    if code == "1234":
        return {"status": "error", "error_type": "rate_limit", "message": "額度"}
    return {"status": "success", "indicators": {"k": 80.0, "d": 70.0, "i_value": 1.0, "avg_vol_5": 3_000_000}}


def test_prelim_ranking():
    pre, excluded = services.prelim_ranking(_rank_df(), 35, 2.0)
    assert set(pre["Stock Symbol"]) == {"2317", "2330", "9999"}
    assert excluded == ["元大50(0050)"]


def test_screen_ranking():
    res = services.screen_ranking(_rank_df(), fake_analyze, 35, 2.0, 2.0)
    # 5日均量 3000 張 × 2 = 6000：鴻海 10000 通過、台積電 4000 不通過
    assert [r["stock_info"]["Stock Symbol"] for r in res.passed] == ["2317"]
    assert res.no_data == ["假(9999)"] and res.n_prelim == 3 and not res.errors


def test_screen_ranking_errors_sorted():
    df = _rank_df()
    df.loc[1, "Stock Symbol"] = "1234"
    res = services.screen_ranking(df, fake_analyze, 35, 2.0, 2.0)
    assert res.errors[0]["error_type"] == "rate_limit"


def test_filter_concentration():
    raw = pd.DataFrame({
        "編號": [1, 2, 3], "代碼": ["2330", "00878", "2317"], "股票名稱": ["台積電", "國泰永續", "鴻海"],
        "1日集中度": [1, 1, 1], "5日集中度": [3, 3, 1], "10日集中度": [2, 2, 2], "20日集中度": [1, 1, 1],
        "60日集中度": [1, 1, 1], "120日集中度": [1, 1, 1], "10日均量": [5000, 5000, 5000]})
    assert services.filter_concentration(raw, 2000)["代碼"].tolist() == ["2330"]


def test_batch_analyze_dedup_and_errors():
    def fn(c):
        if c == "2":
            raise RuntimeError("boom")
        return {"status": "success"}
    seen = []
    out = services.batch_analyze(["1", "1", "2", "", None, "nan"], fn, lambda i, n, c: seen.append(n))
    assert set(out) == {"1", "2"} and out["2"]["status"] == "error" and seen == [2, 2]


def test_with_lkg_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(scrape_utils, "LKG_DIR", tmp_path)
    data, stale = services.with_lkg("k", lambda: {"v": 1})
    assert data == {"v": 1} and stale is None

    def fail():
        raise ScrapeError("blocked", "403")
    data, stale = services.with_lkg("k", fail)
    assert data == {"v": 1} and stale is not None

    with pytest.raises(ScrapeError):
        services.with_lkg("other", fail)


def test_with_lkg_save_false_leaves_saving_to_caller(tmp_path, monkeypatch):
    """save=False：成功時不存檔（由呼叫端在真的抓到新資料時存），失敗時仍讀回上次成功結果。"""
    monkeypatch.setattr(scrape_utils, "LKG_DIR", tmp_path)
    data, stale = services.with_lkg("k", lambda: {"v": 1}, save=False)
    assert data == {"v": 1} and stale is None and scrape_utils.lkg_load("k") is None

    def fail():
        raise ScrapeError("blocked", "403")
    with pytest.raises(ScrapeError):
        services.with_lkg("k", fail, save=False)
    scrape_utils.lkg_save("k", {"v": 2})
    data, stale = services.with_lkg("k", fail, save=False)
    assert data == {"v": 2} and stale is not None


def test_rank_revenue_skips_illiquid_and_stops_early():
    m = pd.DataFrame({"代碼": ["A", "B", "C", "D", "E"], "名稱": list("abcde"),
                      "最弱月超越前高(%)": [5.0, 50.0, 30.0, 10.0, 40.0]})
    vols = {"A": 900, "B": 100, "C": 800, "D": None, "E": 600}
    asked = []
    out = services.rank_revenue(m, lambda c: (asked.append(c), vols[c])[1], top_n=2, min_vol_lots=500)
    assert list(out["代碼"]) == ["E", "C"] and list(out["排名"]) == [1, 2]
    assert list(out["20日均量(張)"]) == [600, 800]
    assert asked == ["B", "E", "C"]                                    # 依排名問，湊滿就停
    assert services.rank_revenue(m.iloc[:0], lambda c: 1).empty


def test_revenue_cutoff_and_rebalance_date():
    assert services.revenue_cutoff(202610) == pd.Timestamp("2026-11-11")
    assert services.revenue_cutoff(202612) == pd.Timestamp("2027-01-11")
    cal = pd.bdate_range("2026-11-01", "2026-11-30")
    assert services.revenue_rebalance_date(202610, cal) == pd.Timestamp("2026-11-11")
    assert services.revenue_rebalance_date(202611, cal) is None
    assert services.parse_ym("2026/10") == 202610 and services.parse_ym("x") is None


def test_vol20_lots_asof_excludes_cutoff_day():
    idx = pd.bdate_range("2026-10-01", periods=40)
    price = pd.DataFrame({"Volume": [1000.0] * 30 + [9_000_000.0] * 10}, index=idx)
    cut = idx[30]                                                       # 量放大的第一天：不算進去
    assert services.vol20_lots_asof(price, cut) == 1.0
    assert services.vol20_lots_asof(price, idx[10]) is None             # 不足 20 天
    assert services.vol20_lots_asof(price.rename(columns={"Volume": "volume"}), cut) == 1.0


def test_rebalance_list():
    cur = pd.DataFrame({"排名": [1, 2, 3], "代碼": ["A", "B", "C"], "名稱": ["a", "b", "c"]})
    prev = pd.DataFrame({"排名": [1, 2], "代碼": ["C", "D"], "名稱": ["c", "d"]})
    t = services.rebalance_list(cur, prev)
    assert list(t["動作"]) == ["買進", "買進", "續抱", "賣出"]
    assert list(t["代碼"]) == ["A", "B", "C", "D"]
    row_c = t[t["代碼"] == "C"].iloc[0]
    assert row_c["本月排名"] == 3 and row_c["上月排名"] == 1
    assert list(services.rebalance_list(cur, pd.DataFrame())["動作"]) == ["買進"] * 3


def test_previous_ranked_uses_previous_month_and_cutoff(monkeypatch):
    import revenue_screener as rs
    seen = {}
    m = pd.DataFrame({"代碼": ["A", "B"], "名稱": ["a", "b"], "最弱月超越前高(%)": [1.0, 2.0]})
    monkeypatch.setattr(rs, "screen_month", lambda y, mo, p: (seen.setdefault("ym", y * 100 + mo), m)[1:] + (None, None, None))
    idx = pd.bdate_range("2026-09-01", "2026-11-30")
    def price_fn(code):
        vol = 600_000.0 if code == "A" else 100_000.0
        return pd.DataFrame({"Volume": vol}, index=idx)
    prev_ym, out = services.previous_ranked({"yoy_min": 0.0, "lookback_years": 4, "per_company_month": False},
                                            202610, price_fn, top_n=20, min_vol_lots=500)
    assert prev_ym == 202609 and seen["ym"] == 202609
    assert list(out["代碼"]) == ["A"]                                   # B 量不足


# ── 月營收換股計畫（MCP revenue_rebalance／每月排程用）─────────────────────────
def _plan_inputs(monkeypatch):
    idx = pd.bdate_range("2026-03-02", "2026-12-10")
    px = pd.DataFrame({"high": 10.0, "low": 9.0, "close": 9.5, "volume": 2_000_000.0}, index=idx)
    cur = pd.DataFrame({"代碼": ["1101", "1102", "1103"], "名稱": ["甲", "乙", "丙"],
                        "營收月份": ["2026/11"] * 3, "最弱月超越前高(%)": [30.0, 20.0, 10.0]})
    prev = pd.DataFrame({"排名": [1, 2], "代碼": ["1103", "1104"], "名稱": ["丙", "丁"],
                         "最弱月超越前高(%)": [9.0, 8.0], "20日均量(張)": [2000, 2000]})
    monkeypatch.setattr(services, "previous_ranked", lambda *a, **k: (202610, prev))
    return cur, (lambda c: px)


def test_revenue_rebalance_plan_actions(monkeypatch):
    cur, price_fn = _plan_inputs(monkeypatch)
    plan = services.revenue_rebalance_plan(cur, {}, price_fn, pd.Timestamp("2026-12-11"), mom_n=2, top_n=3, min_vol_lots=500)
    assert (plan["cur_ym"], plan["prev_ym"], plan["complete"]) == (202611, 202610, True)
    assert plan["cutoff"] == plan["before"] == pd.Timestamp("2026-12-11")
    assert list(plan["current"]["代碼"]) == ["1101", "1102"]          # 同分依原排名取 2 檔
    acts = dict(zip(plan["actions"]["代碼"], plan["actions"]["動作"]))
    assert acts == {"1101": "買進", "1102": "買進", "1103": "賣出", "1104": "賣出"}


def test_revenue_rebalance_plan_before_cutoff_is_incomplete(monkeypatch):
    cur, price_fn = _plan_inputs(monkeypatch)
    plan = services.revenue_rebalance_plan(cur, {}, price_fn, pd.Timestamp("2026-12-03"), mom_n=None, top_n=3, min_vol_lots=500)
    assert plan["complete"] is False and plan["before"] == pd.Timestamp("2026-12-04")
    acts = dict(zip(plan["actions"]["代碼"], plan["actions"]["動作"]))
    assert acts == {"1101": "買進", "1102": "買進", "1103": "續抱", "1104": "賣出"}


def test_revenue_rebalance_day_skips_weekend():
    day = services.revenue_rebalance_day(202608, lambda d: d.weekday() < 5)   # 2026-09-11 是週五
    assert day == pd.Timestamp("2026-09-11")
    assert services.revenue_rebalance_day(202603, lambda d: d.weekday() < 5) == pd.Timestamp("2026-04-13")  # 4/11 週六
