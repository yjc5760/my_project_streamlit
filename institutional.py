# institutional.py
"""
三大法人買賣超（FinMind TaiwanStockInstitutionalInvestorsBuySell）與外資持股比（TaiwanStockShareholding）。

- 外資＝外資及陸資（不含外資自營商）＋外資自營商；自營商＝自行買賣＋避險。單位一律換算成「張」。
- 連續買賣超天數：從最新一天往回數同方向的天數（正＝連買、負＝連賣、0＝最新一天沒有買賣超）。
- Streamlit 個股頁、選股結果表、MCP 共用。
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

import finmind_client
from scrape_utils import disk_memo

NAME_MAP = {
    "Foreign_Investor": "外資", "Foreign_Dealer_Self": "外資",
    "Investment_Trust": "投信",
    "Dealer_self": "自營商", "Dealer_Hedging": "自營商",
}
INVESTORS = ("外資", "投信", "自營商")
STREAK_SIGNAL = 3            # 連續買超／賣超幾日以上列入訊號
TRUST_PCT_SIGNAL = 0.5       # 投信近 20 日買超占股本（%）達此值列入訊號


def net_table(raw: pd.DataFrame) -> pd.DataFrame:
    """FinMind 原始資料 → 每日買賣超（張）：index＝日期，欄位 外資、投信、自營商、合計。"""
    if raw is None or raw.empty:
        return pd.DataFrame(columns=[*INVESTORS, "合計"], dtype=float)
    df = raw.copy()
    df["who"] = df["name"].map(NAME_MAP)
    df = df.dropna(subset=["who"])
    df["net"] = (pd.to_numeric(df["buy"], errors="coerce").fillna(0)
                 - pd.to_numeric(df["sell"], errors="coerce").fillna(0)) / 1000
    out = df.pivot_table(index=pd.to_datetime(df["date"]), columns="who", values="net", aggfunc="sum")
    out = out.reindex(columns=list(INVESTORS)).fillna(0.0).sort_index()
    out.index.name = "date"
    out.columns.name = None
    out["合計"] = out[list(INVESTORS)].sum(axis=1)
    return out.round(3)


def streak(s: pd.Series) -> int:
    """從最後一天往回數同號天數：正＝連續買超 N 日、負＝連續賣超 N 日、0＝最後一天為 0。"""
    v = np.sign(pd.Series(s).dropna().to_numpy())
    if len(v) == 0 or v[-1] == 0:
        return 0
    n = 0
    for x in v[::-1]:
        if x != v[-1]:
            break
        n += 1
    return int(n * v[-1])


@disk_memo("institutional", 3 * 3600)               # 盤後約 15:00 公布；3 小時內不重抓
def fetch_institutional(code: str, days: int = 120) -> pd.DataFrame:
    """近 days 個交易日的三大法人買賣超（張）。沒資料 raise FinMindError。"""
    start = date.today() - timedelta(days=int(days * 1.6) + 10)
    raw = finmind_client.fetch("TaiwanStockInstitutionalInvestorsBuySell", str(code).strip(), start,
                               allow_empty=False)
    return net_table(raw).tail(days)


@disk_memo("shareholding", 12 * 3600)
def fetch_shareholding(code: str, days: int = 120) -> pd.DataFrame:
    """外資持股比（%）與已發行股數：index＝日期，欄位 外資持股比(%)、已發行股數。"""
    start = date.today() - timedelta(days=int(days * 1.6) + 10)
    raw = finmind_client.fetch("TaiwanStockShareholding", str(code).strip(), start, allow_empty=False)
    df = pd.DataFrame({
        "外資持股比(%)": pd.to_numeric(raw["ForeignInvestmentSharesRatio"], errors="coerce"),
        "已發行股數": pd.to_numeric(raw["NumberOfSharesIssued"], errors="coerce"),
    })
    df.index = pd.to_datetime(raw["date"])
    df.index.name = "date"
    return df.dropna().sort_index().tail(days)


def summarize(net: pd.DataFrame, holding: pd.DataFrame | None = None) -> dict:
    """
    摘要：各法人今日／近 5 日／近 20 日買賣超（張）與連續天數；有持股資料時加上
    外資持股比與 20 日變化、外資與投信近 20 日買超占股本。signals 只陳述事實，不下買賣結論。
    """
    if net is None or net.empty:
        return {"signals": []}
    out: dict = {"資料日期": str(net.index[-1].date()), "單位": "張", "法人": {}}
    for who in (*INVESTORS, "合計"):
        s = net[who]
        out["法人"][who] = {"今日": round(float(s.iloc[-1]), 1), "近5日": round(float(s.tail(5).sum()), 1),
                          "近20日": round(float(s.tail(20).sum()), 1), "連續天數": streak(s)}
    sig = []
    for who in ("外資", "投信"):
        n = out["法人"][who]["連續天數"]
        if abs(n) >= STREAK_SIGNAL:
            sig.append(f"{who}連續{'買' if n > 0 else '賣'}超 {abs(n)} 日")
    f0, t0 = out["法人"]["外資"]["今日"], out["法人"]["投信"]["今日"]
    if f0 > 0 and t0 > 0:
        sig.append("外資、投信今日同步買超")
    elif f0 < 0 and t0 < 0:
        sig.append("外資、投信今日同步賣超")
    if holding is not None and not holding.empty:
        shares = float(holding["已發行股數"].iloc[-1])
        ratio = holding["外資持股比(%)"]
        out["外資持股比(%)"] = round(float(ratio.iloc[-1]), 2)
        if len(ratio) > 20:
            out["外資持股比20日變化(百分點)"] = round(float(ratio.iloc[-1] - ratio.iloc[-21]), 2)
        if shares > 0:
            out["已發行張數"] = round(shares / 1000)
            for who in ("外資", "投信"):
                pct = out["法人"][who]["近20日"] * 1000 / shares * 100
                out[f"{who}近20日買超占股本(%)"] = round(pct, 3)
            tp = out["投信近20日買超占股本(%)"]
            if tp >= TRUST_PCT_SIGNAL:
                sig.append(f"投信近 20 日買超達股本 {tp:.2f}%")
    out["signals"] = sig
    return out


def table_columns(net: pd.DataFrame) -> dict:
    """選股結果表用的欄位（數字；算不出來為 NaN）。"""
    if net is None or net.empty:
        return {}
    return {"外資5日(張)": round(float(net["外資"].tail(5).sum())),
            "投信5日(張)": round(float(net["投信"].tail(5).sum())),
            "外資連續(日)": streak(net["外資"]), "投信連續(日)": streak(net["投信"])}


def plot_institutional(net: pd.DataFrame, close: pd.Series | None = None, title: str = ""):
    """
    上：收盤價（左軸）與外資、投信累計買賣超（右軸，張）。
    下：每日買賣超長條（外資、投信、自營商）。
    顏色用系列色（藍／琥珀／紫），不用紅綠（紅綠在本 app 只代表漲跌）。
    """
    from plotly.subplots import make_subplots
    from viz import SERIES, legend_top

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.06, row_heights=[0.55, 0.45],
                        specs=[[{"secondary_y": True}], [{"secondary_y": False}]])
    x = net.index
    if close is not None and len(close):
        c = close.reindex(x).ffill()
        fig.add_scatter(x=x, y=c, name="收盤價", mode="lines", line=dict(color="#898781", width=1.6),
                        row=1, col=1, secondary_y=False)
    for who, color in (("外資", SERIES[0]), ("投信", SERIES[1])):
        fig.add_scatter(x=x, y=net[who].cumsum(), name=f"{who}累計", mode="lines",
                        line=dict(color=color, width=2), row=1, col=1, secondary_y=True)
    for who, color in zip(INVESTORS, SERIES):
        fig.add_bar(x=x, y=net[who], name=f"{who}買賣超", marker_color=color, opacity=0.85,
                    row=2, col=1, legendgroup="bar")
    fig.add_hline(y=0, line_width=1, line_color="#898781", opacity=0.6, row=2, col=1)
    fig.update_yaxes(title_text="收盤價", row=1, col=1, secondary_y=False)
    fig.update_yaxes(title_text="累計（張）", row=1, col=1, secondary_y=True, showgrid=False)
    fig.update_yaxes(title_text="每日（張）", row=2, col=1)
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    fig.update_layout(title=title or None, height=560, barmode="group", bargap=0.15,
                      margin=dict(l=10, r=10, t=50 if title else 30, b=10), hovermode="x unified")
    legend_top(fig)
    return fig
