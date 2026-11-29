"""
Streamlit 畫面冒煙測試（AppTest；假資料、不連網）：
- 各功能頁能跑完，fragment 內的選單／開關可以操作
- 「上次成功結果」只在真的重新抓取時存檔（畫面重跑不重抓、不重存），抓取失敗時會讀回
"""
from datetime import date
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import finmind_client
import institutional
import scrape_utils
import services
import views.common as vc
from local_screener import ScreenerError
from quality_screener import holders_rising
from tests.conftest import make_ohlcv

APP = str(Path(__file__).resolve().parents[1] / "streamlit_app.py")


@pytest.fixture
def app(tmp_path, monkeypatch):
    st.cache_data.clear()
    monkeypatch.setattr(scrape_utils, "LKG_DIR", tmp_path / "lkg")
    for k in ("LKG_GIST_ID", "LKG_GITHUB_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(vc, "fetch_price_history",
                        lambda code, days=300: make_ohlcv(n=205, seed=int(code) % 97))
    from tests.test_institutional import fake_net
    monkeypatch.setattr(institutional, "fetch_institutional", lambda code, days=120: fake_net(n=days, seed=int(code) % 7))

    def no_holding(code, days=120):
        raise RuntimeError("測試不連網")
    monkeypatch.setattr(institutional, "fetch_shareholding", no_holding)
    taiex = make_ohlcv(n=300, seed=5, trend=0.4)                       # 加權指數（目前大盤狀態用）
    monkeypatch.setattr(finmind_client, "price_history",
                        lambda code, start, end: taiex if code == "TAIEX" else (_ for _ in ()).throw(RuntimeError("不連網")))
    saves, real_save = [], scrape_utils.lkg_save
    monkeypatch.setattr(vc, "lkg_save", lambda key, data: (saves.append(key), real_save(key, data))[1])
    at = AppTest.from_file(APP, default_timeout=60)
    at.saves = saves
    yield at
    st.cache_data.clear()


def _click(at, label):
    next(b for b in at.sidebar.button if b.label == label).click()
    return at.run()


def _n_charts(at) -> int:
    return len(at.get("plotly_chart"))


def test_concentration_page_saves_lkg_only_on_fetch(app, monkeypatch):
    raw = pd.DataFrame({
        "編號": [1, 2], "代碼": ["2330", "2317"], "股票名稱": ["台積電", "鴻海"],
        "1日集中度": [5.0, 3.0], "5日集中度": [4.0, 3.5], "10日集中度": [3.0, 2.0], "20日集中度": [1.0, 1.0],
        "60日集中度": [0.5, 0.2], "120日集中度": [0.1, 0.1], "10日均量": [30000, 20000]})
    fetches = []
    monkeypatch.setattr(vc, "fetch_stock_concentration_data", lambda: (fetches.append(1), raw.copy())[1])

    at = _click(app.run(), "1日籌碼集中度選股")
    assert not at.exception
    assert len(at.dataframe) == 1 and app.saves == ["concentration"]
    n = _n_charts(at)

    at.selectbox(key="pick_conc").select("台積電 (2330)").run()        # 挑一檔看技術分析圖
    assert not at.exception and _n_charts(at) == n + 1
    at.selectbox(key="conc_bar_select").select("鴻海(2317)").run()     # 個股集中度長條圖換一檔
    assert not at.exception
    assert len(fetches) == 1 and app.saves == ["concentration"]        # 畫面重跑：不重抓、不重存


def test_screen103_page_uses_histories_and_falls_back_to_lkg(app, monkeypatch):
    matches = pd.DataFrame([{
        "代碼": "2330", "名稱": "台積電", "市場": "上市", "股價日期": "2026/11/27", "成交": 100.0,
        "漲跌價": 3.0, "漲跌幅": 3.1, "成交張數": 30000, "紅K棒幅": 3.0, "季線乖離": 1.0, "日K": 60.0,
        "日D": 50.0, "週K": 30.0, "週K變化": 5.0, "月季線差(%)": -1.0, "量比": 1.8, "POC": 99.0,
        "價值區下緣": 95.0, "價值區上緣": 103.0, "距POC(%)": 1.0}])
    runs = []

    def fake(params):
        runs.append(1)
        return {"matches": matches, "trade_date": date(2026, 11, 27), "prev_date": date(2026, 11, 26),
                "source": "twse+tpex", "universe_size": 1800, "n_candidates": 5, "errors": {}, "notes": [],
                "histories": {"2330": make_ohlcv(n=300, seed=3)}}
    monkeypatch.setattr(services, "run_screen_103", fake)

    at = _click(app.run(), "我的選股103（本機計算）")
    assert not at.exception and len(runs) == 1
    assert len(app.saves) == 1 and app.saves[0].startswith("screen103_")
    assert "投信5日(張)" in at.dataframe[0].value.columns                # 1 檔 → 預設附三大法人
    at.toggle(key="inst_103").set_value(False).run()
    assert not at.exception and "投信5日(張)" not in at.dataframe[0].value.columns
    n = _n_charts(at)
    at.selectbox(key="pick_103").select("台積電 (2330)").run()
    assert not at.exception and _n_charts(at) == n + 1
    assert len(runs) == 1 and len(app.saves) == 1

    def fail(params):
        raise ScreenerError("FinMind 限流")
    st.cache_data.clear()                                              # 快取過期後抓取失敗 → 顯示上次成功結果
    monkeypatch.setattr(services, "run_screen_103", fail)
    at.run()
    assert not at.exception and len(at.dataframe) == 1
    assert any("上次成功結果" in w.value for w in at.warning)


def test_single_stock_page_kline_options(app, monkeypatch):
    fig = go.Figure(go.Scatter(x=[1, 2], y=[1, 2]))
    monkeypatch.setattr(vc, "plot_stock_revenue_trend", lambda code: (fig, None))
    monkeypatch.setattr(vc, "plot_stock_major_shareholders", lambda code: (fig, None))

    def no_report(code):
        raise RuntimeError("測試不連網")
    monkeypatch.setattr(vc, "run_financial_snapshot", no_report)

    at = app.run()
    at.sidebar.text_input[0].set_value("2330")
    at = _click(at, "生成個股分析圖")
    assert not at.exception and _n_charts(at) == 5                     # 技術分析、日K線、月營收、大戶、三大法人
    at.toggle(key="kline_vc_2330").set_value(True).run()
    at.radio(key="kline_m_2330").set_value(6).run()
    assert not at.exception and _n_charts(at) == 5
    at.radio(key="inst_d_2330").set_value(60).run()                    # 三大法人區間（fragment）
    assert not at.exception and _n_charts(at) == 5
    assert any("外資" in m.label for m in at.metric)


def test_quality_row_follows_holder_weeks():
    from views.quality import _quality_row
    hd = holders_rising([80.6, 80.5, 80.4, 80.3, 80.2, 80.1, 80.0, 79.9, 79.8], weeks=6, min_up=3)
    row = _quality_row({"代碼": "2330", "名稱": "台積電", "①大戶": hd}, weeks=6)
    assert row["大戶6週增減"] == pytest.approx(0.6) and row["大戶8週增減"] == pytest.approx(0.8)


def test_screen103_shows_market_state(app, monkeypatch):
    import views.backtest as vb
    monkeypatch.setattr(vb, "BT_DIR", Path("/nonexistent"))
    monkeypatch.setattr(services, "run_screen_103", lambda params: {
        "matches": pd.DataFrame(), "trade_date": date(2026, 11, 27), "prev_date": date(2026, 11, 26),
        "source": "twse+tpex", "universe_size": 1800, "n_candidates": 0, "errors": {}, "notes": []})
    at = _click(app.run(), "我的選股103（本機計算）")
    assert not at.exception
    assert any("目前大盤" in c.value and "多頭" in c.value for c in at.caption)


def test_backtest_page(app, tmp_path, monkeypatch):
    import backtest_103 as bt
    import market_regime
    import views.backtest as vb
    from local_screener import Screen103Params
    prices = tmp_path / "prices_yahoo"
    prices.mkdir()
    monkeypatch.setattr(bt, "PRICES_YAHOO", prices)
    monkeypatch.setattr(bt, "CACHE", tmp_path)
    monkeypatch.setattr(bt, "OUT", tmp_path / "bt")
    monkeypatch.setattr(market_regime, "TAIEX_FILE", tmp_path / "taiex.csv")
    for i, code in enumerate(["1101", "2330", "3008"]):
        df = make_ohlcv(n=320, start="2025-01-02", seed=30 + i, trend=0.05)
        df["adj_close"] = df["close"]
        df.rename_axis("date").reset_index().to_csv(prices / f"{code}.csv.gz", index=False)
    p = Screen103Params(vol_min=0, red_k_min=0.0, ma60_dev_min=-50, ma60_dev_max=50, wk_max=100,
                        require_wk_up=False, require_ma20_lt_ma60=False, require_dk_gt_dd=False, vol_ratio=0.8)
    bt.run("2025-01-01", None, "yahoo", p=p, workers=1)
    monkeypatch.setattr(vb, "BT_DIR", tmp_path / "bt")

    at = _click(app.run(), "回測結果：我的選股103")
    assert not at.exception
    assert at.selectbox(key="bt_run").value == "yahoo"
    assert any("目前大盤" in m.value for m in [*at.success, *at.warning])
    n = _n_charts(at)
    assert n >= 4                                                      # 超額、大盤狀態、指數、逐年
    at.radio(key="bt_year").set_value("逐年(停損8%＋持有20日)").run()
    assert not at.exception and _n_charts(at) == n
    at.multiselect(key="bt_tr_state").set_value(["多頭"]).run()
    assert not at.exception

    monkeypatch.setattr(vb, "BT_DIR", tmp_path / "none")               # 沒有回測結果 → 說明怎麼跑
    at.run()
    assert not at.exception and any("找不到回測結果" in i.value for i in at.info)


def test_revenue_page_defaults_to_backtested_view(app, monkeypatch):
    import views.backtest as vb
    monkeypatch.setattr(vb, "REV_DIR", Path("/nonexistent"))
    n = 30
    matches = pd.DataFrame({"代碼": [str(1100 + i) for i in range(n)], "名稱": [f"股{i}" for i in range(n)],
                            "市場": "上市", "營收月份": "2026/10", "檢查月份": "1～10月", "單月營收(億)": 1.0,
                            "月增(%)": 1.0, "年增(%)": 20.0, "最弱月超越前高(%)": [float(i) for i in range(n)]})
    monkeypatch.setattr(services, "run_screen_revenue", lambda params: {
        "matches": matches, "months_loaded": [(2026, m, 1800) for m in range(1, 11)], "universe_size": 1800,
        "n_candidates": n, "errors": {}, "notes": []})
    # 偶數代碼量大、奇數代碼量小（20 日均量 ≈ 4000～6000 張 vs 不到 500 張）
    def fake_hist(code, days=300):
        df = make_ohlcv(n=205, seed=int(code) % 97)
        df["volume"] = 5_000_000.0 if int(code) % 2 == 0 else 100_000.0
        return df
    monkeypatch.setattr(vc, "fetch_price_history", fake_hist)
    at = _click(app.run(), "月營收選股（本機計算）")
    assert not at.exception
    view = at.dataframe[0].value
    assert len(view) == 15 and (view["代碼"].astype(int) % 2 == 0).all()          # 30 檔中只有 15 檔量夠
    assert list(view["最弱月超越前高(%)"]) == sorted(view["最弱月超越前高(%)"], reverse=True)
    # 換股清單：上月＝代碼 1100～1109（量夠的是偶數 5 檔）＋只在上月出現的 9998
    import revenue_screener as rs
    prev = pd.concat([matches.iloc[:10], matches.iloc[[0]].assign(代碼="9998", 名稱="舊股", **{"最弱月超越前高(%)": 99.0})])
    monkeypatch.setattr(rs, "screen_month", lambda y, m, p: (prev.copy(), None, None, None, None))
    at.button(key="rev_rebal_btn").click().run()
    assert not at.exception and not at.error, [e.value for e in at.error]
    tbl = at.dataframe[1].value
    act = lambda a: set(tbl.loc[tbl["動作"] == a, "代碼"])
    assert act("賣出") == {"9998"}
    assert act("續抱") == {"1100", "1102", "1104", "1106", "1108"}
    assert len(act("買進")) == 10 and list(tbl["動作"])[:10] == ["買進"] * 10
    at.number_input(key="rev_minvol").set_value(0).run()
    assert not at.exception and len(at.dataframe[0].value) == 20                # 不限量 → 前 20
    at.radio(key="rev_mode").set_value("全部符合條件").run()
    assert not at.exception and len(at.dataframe[0].value) == n


def test_revenue_backtest_page(app, tmp_path, monkeypatch):
    import backtest_revenue as br
    import views.backtest as vb
    from tests.test_backtest_revenue import env as env_fixture
    env = env_fixture.__wrapped__(tmp_path, monkeypatch)
    br.run(201801, 201812)
    monkeypatch.setattr(vb, "REV_DIR", env / "out")
    at = _click(app.run(), "回測結果：月營收選股")
    assert not at.exception
    assert _n_charts(at) == 2                                                  # 淨值曲線、逐年
    assert any(sh.value == "持有期與出場" for sh in at.subheader)
    at.toggle(key="rbt_log").set_value(False).run()
    at.multiselect(key="rbt_levels").set_value(["月營收選股"]).run()
    assert not at.exception
    assert "月營收前20＋均量≥500張" in vb.revenue_backtest_hint(env / "out")
    monkeypatch.setattr(vb, "REV_DIR", tmp_path / "none")
    at.run()
    assert not at.exception and any("找不到回測結果" in i.value for i in at.info)
