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
    assert not at.exception and _n_charts(at) == 4                     # 技術分析、日K線、月營收、大戶
    at.toggle(key="kline_vc_2330").set_value(True).run()
    at.radio(key="kline_m_2330").set_value(6).run()
    assert not at.exception and _n_charts(at) == 4


def test_quality_row_follows_holder_weeks():
    from views.quality import _quality_row
    hd = holders_rising([80.6, 80.5, 80.4, 80.3, 80.2, 80.1, 80.0, 79.9, 79.8], weeks=6, min_up=3)
    row = _quality_row({"代碼": "2330", "名稱": "台積電", "①大戶": hd}, weeks=6)
    assert row["大戶6週增減"] == pytest.approx(0.6) and row["大戶8週增減"] == pytest.approx(0.8)
