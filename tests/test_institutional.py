"""三大法人：資料整理、連續天數、摘要訊號、圖表。"""
import numpy as np
import pandas as pd

import institutional as inst


def raw_rows(days: dict) -> pd.DataFrame:
    """days：{日期: {FinMind 名稱: (買股數, 賣股數)}}"""
    rows = [{"date": d, "stock_id": "2344", "name": n, "buy": b, "sell": s}
            for d, m in days.items() for n, (b, s) in m.items()]
    return pd.DataFrame(rows)


def fake_net(n=40, seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2026-09-01", periods=n)
    df = pd.DataFrame({"外資": rng.normal(0, 500, n), "投信": rng.normal(0, 50, n), "自營商": rng.normal(0, 80, n)},
                      index=idx)
    df["合計"] = df.sum(axis=1)
    return df


def test_net_table_merges_categories_and_converts_to_lots():
    raw = raw_rows({
        "2026-11-27": {"Foreign_Investor": (26241704, 22304159), "Foreign_Dealer_Self": (1000, 0),
                       "Investment_Trust": (3015165, 0), "Dealer_self": (338366, 706930),
                       "Dealer_Hedging": (300280, 96962), "Unknown": (9e9, 0)},
        "2026-11-26": {"Foreign_Investor": (0, 2000)},
    })
    t = inst.net_table(raw)
    assert list(t.columns) == ["外資", "投信", "自營商", "合計"]
    assert list(t.index.strftime("%Y-%m-%d")) == ["2026-11-26", "2026-11-27"]      # 依日期排序
    last = t.iloc[-1]
    assert last["外資"] == round((26241704 - 22304159 + 1000) / 1000, 3)            # 外資＋外資自營商
    assert last["投信"] == round(3015165 / 1000, 3)
    assert last["自營商"] == round((338366 - 706930 + 300280 - 96962) / 1000, 3)     # 自行買賣＋避險
    assert last["合計"] == round(last["外資"] + last["投信"] + last["自營商"], 3)
    assert t.iloc[0]["投信"] == 0 and t.iloc[0]["外資"] == -2.0                        # 沒有的類別補 0
    assert inst.net_table(pd.DataFrame()).empty


def test_streak():
    assert inst.streak(pd.Series([-1, 2, 3, 4])) == 3
    assert inst.streak(pd.Series([5, -1, -2])) == -2
    assert inst.streak(pd.Series([3, 0])) == 0
    assert inst.streak(pd.Series([], dtype=float)) == 0
    assert inst.streak(pd.Series([1, 1, 1])) == 3


def test_summarize_signals_and_share_ratio():
    net = fake_net()
    net.loc[net.index[-4:], "投信"] = [100, 200, 300, 400]             # 投信連買 4 日
    net.loc[net.index[-1], "外資"] = 800                                # 今日同步買超
    net["合計"] = net[["外資", "投信", "自營商"]].sum(axis=1)
    holding = pd.DataFrame({"外資持股比(%)": np.linspace(18.0, 19.0, 30), "已發行股數": 100_000_000.0},
                           index=pd.bdate_range("2026-09-20", periods=30))
    s = inst.summarize(net, holding)
    assert s["資料日期"] == str(net.index[-1].date())
    assert s["法人"]["投信"]["連續天數"] == 4 and s["法人"]["投信"]["今日"] == 400
    assert s["法人"]["投信"]["近5日"] == round(float(net["投信"].tail(5).sum()), 1)
    assert "投信連續買超 4 日" in s["signals"] and "外資、投信今日同步買超" in s["signals"]
    assert s["外資持股比(%)"] == 19.0 and s["外資持股比20日變化(百分點)"] == round(19.0 - holding.iloc[-21, 0], 2)
    tp = s["投信近20日買超占股本(%)"]
    assert tp == round(net["投信"].tail(20).sum() * 1000 / 1e8 * 100, 3)
    assert ("投信近 20 日買超達股本" in " ".join(s["signals"])) == (tp >= inst.TRUST_PCT_SIGNAL)
    assert inst.summarize(pd.DataFrame()) == {"signals": []}


def test_table_columns_and_plot():
    net = fake_net(seed=3)
    cols = inst.table_columns(net)
    assert set(cols) == {"外資5日(張)", "投信5日(張)", "外資連續(日)", "投信連續(日)"}
    assert cols["外資5日(張)"] == round(float(net["外資"].tail(5).sum()))
    close = pd.Series(np.linspace(50, 60, 60), index=pd.bdate_range("2026-08-20", periods=60))
    fig = inst.plot_institutional(net, close, "測試")
    names = [t.name for t in fig.data]
    assert names[:3] == ["收盤價", "外資累計", "投信累計"] and "自營商買賣超" in names
    assert np.allclose(fig.data[1].y, net["外資"].cumsum())
    assert len(inst.plot_institutional(net).data) == 5                 # 沒有股價也能畫


def test_fetch_institutional_uses_finmind(monkeypatch):
    calls = []
    raw = raw_rows({f"2026-11-{d:02d}": {"Investment_Trust": (1000 * d, 0)} for d in range(2, 28) if d % 7 not in (0, 1)})
    monkeypatch.setattr(inst.finmind_client, "fetch",
                        lambda ds, code, start, allow_empty=True: (calls.append((ds, code)), raw)[1])
    t = inst.fetch_institutional("2344", 5)
    assert calls == [("TaiwanStockInstitutionalInvestorsBuySell", "2344")] and len(t) == 5
