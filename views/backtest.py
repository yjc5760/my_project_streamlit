"""
策略回測結果：讀 backtest_103.py／backtest_revenue.py 的輸出（不在畫面上跑回測）。

優先讀本機 mcp_output/（剛跑完的最新結果，不進版控）；沒有時讀 backtest_results/
（publish_backtests.py 複製進版控的版本，Streamlit Cloud 上用這份）。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from viz import DOWN_COLOR, NEUTRAL_COLOR, SERIES, UP_COLOR, legend_top
from views.common import current_market_state

ROOT = Path(__file__).resolve().parents[1]


def _result_dir(local: Path, bundled: Path, multi_run: bool) -> Path:
    """本機有回測結果就用本機的，否則用進版控的那份。"""
    if local.exists():
        if multi_run and any((d / "summary.json").exists() for d in local.iterdir() if d.is_dir()):
            return local
        if not multi_run and (local / "summary.json").exists():
            return local
    return bundled


def _csv_file(d: Path, name: str) -> Path | None:
    """name.csv，或 publish_backtests.py 壓縮過的 name.csv.gz。"""
    for f in (d / f"{name}.csv", d / f"{name}.csv.gz"):
        if f.exists():
            return f
    return None


BT_DIR = _result_dir(ROOT / "mcp_output" / "backtest_103", ROOT / "backtest_results" / "backtest_103", True)
STATE_COLOR = {"多頭": "rgba(224,79,78,0.10)", "空頭": "rgba(31,154,94,0.10)", "盤整": "rgba(0,0,0,0)"}


def list_runs(base: Path | None = None) -> list[str]:
    """有 summary.json 的回測版本，最新的排前面。"""
    base = base or BT_DIR
    if not base.exists():
        return []
    runs = [d for d in base.iterdir() if (d / "summary.json").exists()]
    return [d.name for d in sorted(runs, key=lambda d: (d / "summary.json").stat().st_mtime, reverse=True)]


@st.cache_data(show_spinner=False)
def load_run(path: str, mtime: float) -> dict:
    """讀一個回測版本（mtime 作為快取鍵：重跑回測後自動重讀）。"""
    d = Path(path)
    out = {"summary": json.loads((d / "summary.json").read_text(encoding="utf-8"))}
    for name in ("trades", "market_index"):
        f = _csv_file(d, name)
        if f:
            df = pd.read_csv(f, encoding="utf-8-sig")
            out[name] = df
    return out


def _tbl(d: dict, cols: list[str] | None = None) -> pd.DataFrame:
    df = pd.DataFrame(d).T
    if cols:
        df = df[[c for c in cols if c in df.columns]]
    return df


def _excess_color(v) -> str:
    if v is None or pd.isna(v):
        return NEUTRAL_COLOR
    return UP_COLOR if v > 0 else DOWN_COLOR


def _bar(labels, values, title: str, y_title: str, key: str):
    vals = [None if v is None or pd.isna(v) else float(v) for v in values]
    fig = go.Figure(go.Bar(x=list(labels), y=vals, marker_color=[_excess_color(v) for v in vals],
                           text=[f"{v:+.2f}" if v is not None else "" for v in vals], textposition="outside"))
    fig.add_hline(y=0, line_width=1, line_color="#898781")
    fig.update_layout(title=title, height=320, margin=dict(l=10, r=10, t=40, b=10), yaxis_title=y_title)
    st.plotly_chart(fig, width="stretch", key=key)


def regime_rows(rc: dict) -> pd.DataFrame:
    """大盤濾網結果 → 一張表（全部、各濾網符合／不符合、三態）。"""
    rows = {"全部": rc["全部"]}
    for label, d in rc["濾網"].items():
        rows[f"{label}：符合"] = d["符合"]
        rows[f"{label}：不符合"] = d["不符合"]
    for s, d in rc["大盤狀態"].items():
        rows[f"大盤{s}"] = d
    cols = ["筆數", "天數比例(%)", "10日勝率(%)", "10日平均(%)", "10日超額平均(%)", "10日贏過全市場(%)",
            "20日平均(%)", "20日超額平均(%)", "停損8%＋持有20日平均(%)", "停損8%＋持有20日獲利因子",
            "同狀態全市場10日平均(%)"]
    return _tbl(rows, cols)


def _index_chart(mi: pd.DataFrame, index_name: str, trades: pd.DataFrame | None, key: str):
    """大盤指數（多頭紅底、空頭綠底）＋每月訊號的 10 日超額平均。"""
    from market_regime import regimes
    from plotly.subplots import make_subplots
    s = mi.set_index(pd.to_datetime(mi["date"]))[index_name].dropna()
    R = regimes(s)
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.62, 0.38], vertical_spacing=0.06)
    fig.add_scatter(x=R.index, y=R["close"], name=index_name, line=dict(color=SERIES[0], width=1.6), row=1, col=1)
    fig.add_scatter(x=R.index, y=R["ma60"], name="季線", line=dict(color=SERIES[1], width=1, dash="dot"), row=1, col=1)
    st_ = R["state"].fillna("")
    grp = (st_ != st_.shift()).cumsum()
    for _, g in R.groupby(grp):
        state = g["state"].iloc[0]
        if state in ("多頭", "空頭"):
            fig.add_vrect(x0=g.index[0], x1=g.index[-1], fillcolor=STATE_COLOR[state], line_width=0,
                          layer="below", row=1, col=1)
    if trades is not None and "持有10日(%)" in trades and "訊號日" in trades:
        t = trades.assign(m=pd.to_datetime(trades["訊號日"]).dt.to_period("M").dt.to_timestamp())
        mon = t.groupby("m")["持有10日(%)"].agg(["mean", "size"])
        fig.add_bar(x=mon.index, y=mon["mean"], name="每月訊號 10 日平均報酬(%)",
                    marker_color=[_excess_color(v) for v in mon["mean"]],
                    customdata=mon["size"], hovertemplate="%{x|%Y-%m}：%{y:.2f}%（%{customdata} 筆）<extra></extra>",
                    row=2, col=1)
    fig.update_yaxes(title_text="指數", row=1, col=1)
    fig.update_yaxes(title_text="10日報酬(%)", row=2, col=1)
    fig.update_layout(height=520, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified")
    legend_top(fig)
    st.plotly_chart(fig, width="stretch", key=key)


def _current_state_box(rc: dict, index_name: str):
    """目前大盤狀態（加權指數，FinMind）對照回測中同狀態的表現。"""
    cur = current_market_state()
    if not cur:
        st.caption("目前大盤狀態：抓不到加權指數（FinMind），略過。")
        return
    state = cur["狀態"]
    row = rc["大盤狀態"].get(state, {})
    ex = row.get("10日超額平均(%)")
    msg = (f"目前大盤（加權指數 {cur['收盤']:,.0f}，{cur['日期']}）：**{state}**　"
           f"→ 回測中「大盤{state}」時的訊號 {row.get('筆數', 0)} 筆，10 日超額平均 "
           f"**{ex:+.2f}%**" if ex is not None else f"目前大盤：**{state}**")
    if index_name != "加權指數":
        msg += f"（回測分組用的是{index_name}，兩者狀態大致同向但不完全相同）"
    (st.success if (ex or 0) > 0 else st.warning)(msg)


def regime_hint() -> str | None:
    """給選股103頁：目前大盤狀態，以及本機回測中同狀態的 10 日超額報酬（沒有回測結果就只回狀態）。"""
    cur = current_market_state()
    if not cur:
        return None
    state = cur["狀態"]
    msg = f"目前大盤（加權指數 {cur['收盤']:,.0f}，{cur['日期']}）：**{state}**"
    runs = list_runs()
    if runs:
        run = "yahoo" if "yahoo" in runs else runs[0]
        d = BT_DIR / run
        s = load_run(str(d), (d / "summary.json").stat().st_mtime)["summary"]
        rcs = s.get("大盤濾網") or {}
        if rcs:
            idx = "加權指數" if "加權指數" in rcs else next(iter(rcs))
            row = rcs[idx]["大盤狀態"].get(state, {})
            if row.get("10日超額平均(%)") is not None:
                msg += (f"；回測（{idx}分組）中大盤{state}時的訊號 {row['筆數']} 筆，"
                        f"10 日勝率 {row['10日勝率(%)']}%、超額平均 {row['10日超額平均(%)']:+.2f}%")
    return msg


def display_backtest_results():
    st.header("🧪 策略回測：我的選股103")
    runs = list_runs()
    if not runs:
        st.info("找不到回測結果。回測在本機執行：\n\n"
                "`.venv-mcp\\Scripts\\python backtest_103.py run --source yahoo`\n\n"
                "結果寫在 `mcp_output/backtest_103/`；要在 Streamlit Cloud 上顯示，再執行 "
                "`.venv-mcp\\Scripts\\python publish_backtests.py` 並 commit `backtest_results/`。")
        return
    c1, c2 = st.columns([1, 2])
    run = c1.selectbox("回測版本", runs, index=runs.index("yahoo") if "yahoo" in runs else 0, key="bt_run")
    d = BT_DIR / run
    data = load_run(str(d), (d / "summary.json").stat().st_mtime)
    s = data["summary"]
    c2.caption(f"資料來源 {s.get('資料來源')}；期間 {s['期間'][0]} ～ {s['期間'][1]}；股票池 {s.get('股票池')} 檔；"
               f"訊號 {s.get('訊號數')} 筆（開盤漲停買不到 {s.get('開盤漲停買不到', 0)}、資料疑似錯誤剔除 "
               f"{s.get('資料疑似錯誤剔除', 0)}）→ 可交易 {s.get('可交易筆數')} 筆；成本 {s.get('成本')}；"
               "隔日開盤進場、還原價計算。")
    if "固定持有" not in s:
        st.warning("這個版本沒有交易。")
        return

    st.subheader("固定持有天數")
    hold = _tbl(s["固定持有"], ["筆數", "勝率(%)", "平均(%)", "中位數(%)", "獲利因子", "超額報酬平均(%)",
                                "贏過全市場比例(%)", "同日全市場平均(%)", "最差(%)", "最佳(%)"])
    st.dataframe(hold)
    if "超額報酬平均(%)" in hold:
        h = hold["超額報酬平均(%)"].dropna()
        _bar(h.index, h.values, "超額報酬平均（減去同日全市場等權買進）", "%", "bt_hold")
    st.caption("超額報酬＝每筆報酬 − 同一天全部股票等權買進、持有同樣天數的平均報酬；"
               "平均高於中位數很多，代表報酬集中在少數大漲的交易。")

    rcs = s.get("大盤濾網") or {}
    st.subheader("大盤濾網：策略在哪種市場有效")
    if not rcs:
        st.info("這個版本是加入大盤濾網之前跑的；重跑 `backtest_103.py run` 就會有。")
    else:
        idx = st.radio("大盤指數", list(rcs), horizontal=True, key="bt_idx",
                       help="加權指數需先執行 backtest_103.py fetch-index；全市場等權指數用回測股票池自行計算")
        rc = rcs[idx]
        st.caption(f"依「訊號日收盤」的大盤狀態分組（隔日才進場，沒有用到未來資料）。{rc.get('狀態定義', '')}")
        _current_state_box(rc, idx)
        tbl = regime_rows(rc)
        st.dataframe(tbl)
        ex = tbl["10日超額平均(%)"] if "10日超額平均(%)" in tbl else None
        if ex is not None:
            _bar(ex.index, ex.values, "各大盤狀態下的 10 日超額報酬平均", "%", f"bt_regime_{idx}")
        mi = data.get("market_index")
        if mi is not None and idx in mi.columns:
            _index_chart(mi, idx, data.get("trades"), key=f"bt_index_{idx}")
            st.caption("上圖：大盤指數與季線，紅底＝多頭、綠底＝空頭；下圖：每個月出現的訊號，持有 10 日的平均報酬。")

    st.subheader("出場規則")
    rules = s.get("出場規則", {})
    if rules:
        df = _tbl(rules, ["筆數", "勝率(%)", "平均(%)", "中位數(%)", "獲利因子", "平均持有天數", "最差(%)", "最佳(%)"])
        df["出場原因"] = [", ".join(f"{k} {v}" for k, v in (r.get("出場原因") or {}).items()) for r in rules.values()]
        st.dataframe(df)

    st.subheader("逐年表現")
    yr_key = st.radio("出場方式", [k for k in ("逐年(持有10日)", "逐年(停損8%＋持有20日)") if k in s],
                      format_func=lambda k: k[3:-1], horizontal=True, key="bt_year")
    yr = _tbl(s[yr_key], ["筆數", "勝率(%)", "平均(%)", "中位數(%)", "獲利因子"])
    yr.index = yr.index.astype(str)
    st.dataframe(yr)
    _bar(yr.index, yr["平均(%)"].values, "每年平均報酬", "%", f"bt_year_{yr_key}")

    abl = s.get("條件拆解(持有10日)")
    if abl:
        st.subheader("條件拆解（拿掉一個條件，持有 10 日）")
        st.dataframe(_tbl(abl))
        st.caption("拿掉某條件後超額報酬變好，代表該條件在這段期間沒有幫助。")

    poc = s.get("POC 比較")
    if poc:
        st.subheader("POC 比較")
        st.dataframe(pd.DataFrame({k: {c: v for c, v in r.items() if not isinstance(v, dict)}
                                   for k, r in poc.items()}).T)

    trades = data.get("trades")
    if trades is not None and not trades.empty:
        with st.expander(f"交易明細（{len(trades)} 筆）"):
            df = trades.copy()
            if "大盤狀態" in df:
                pick = st.multiselect("大盤狀態", ["多頭", "盤整", "空頭"], key="bt_tr_state")
                if pick:
                    df = df[df["大盤狀態"].isin(pick)]
            cols = ["代碼", "訊號日", "進場日", "大盤狀態", "持有5日(%)", "持有10日(%)", "持有20日(%)",
                    "停損8%＋持有20日", "20日內最大浮虧(%)", "red_k", "vol_lots", "week_k"]
            st.dataframe(df[[c for c in cols if c in df.columns]], hide_index=True)

    st.caption("已知偏誤：股票池為目前仍上市櫃的普通股（存活者偏誤）。本頁只顯示既有結果，"
               "重新回測請在本機執行 backtest_103.py。")


# ──────────────────────────────────────────────────────────────────────────────
# 月營收／四條件選股回測（backtest_revenue.py → mcp_output/backtest_revenue/）
# ──────────────────────────────────────────────────────────────────────────────
REV_DIR = _result_dir(ROOT / "mcp_output" / "backtest_revenue", ROOT / "backtest_results" / "backtest_revenue", False)
REV_BENCH = "基準（全市場等權）"


def _ranked_level(levels) -> str | None:
    return next((lv for lv in levels if "均量" in lv), None)


@st.cache_data(show_spinner=False)
def load_revenue_run(path: str, mtime: float) -> dict:
    d = Path(path)
    out = {"summary": json.loads((d / "summary.json").read_text(encoding="utf-8"))}
    for name in ("monthly", "picks"):
        f = _csv_file(d, name)
        if f:
            out[name] = pd.read_csv(f, encoding="utf-8-sig", dtype={"代碼": str})
    return out


def _revenue_data(base: Path | None = None) -> dict | None:
    d = base or REV_DIR
    f = d / "summary.json"
    if not f.exists():
        return None
    return load_revenue_run(str(d), f.stat().st_mtime)


def revenue_backtest_hint(base: Path | None = None) -> str | None:
    """給月營收選股頁：回測驗證版的歷史表現一句話（沒有回測結果回傳 None）。"""
    data = _revenue_data(base)
    if not data or "月調倉" not in data["summary"]:
        return None
    s = data["summary"]
    lv = _ranked_level(s["月調倉"])
    if not lv:
        return None
    r = s["月調倉"][lv]
    yrs = s.get("穩健性", {}).get(lv, {}).get("正超額年數", "")
    return (f"回測（{s['期間'][0]}～{s['期間'][1]}，每月 11 日後第一個交易日換股）：{lv} 年化 {r['年化報酬(%)']}%，"
            f"全市場等權 {r['基準年化(%)']}%；贏過大盤的年份 {yrs}；最大回撤 {r['最大回撤(%)(月資料)']}%。"
            "詳見側邊欄「回測結果：月營收選股」")


# 動能分數版（backtest_momentum_score.py → mcp_output/backtest_momentum_score/）
MOM_DIR = _result_dir(ROOT / "mcp_output" / "backtest_momentum_score",
                      ROOT / "backtest_results" / "backtest_momentum_score", False)
MOM_CURRENT = "現行：前20"


@st.cache_data(show_spinner=False)
def load_momentum_run(path: str, mtime: float) -> dict:
    d = Path(path)
    out = {"summary": json.loads((d / "summary.json").read_text(encoding="utf-8"))}
    for name in ("yearly", "curves"):
        f = _csv_file(d, name)
        if f:
            out[name] = pd.read_csv(f, encoding="utf-8-sig")
    return out


def _momentum_data(base: Path | None = None) -> dict | None:
    d = base or MOM_DIR
    f = d / "summary.json"
    if not f.exists():
        return None
    return load_momentum_run(str(d), f.stat().st_mtime)


def _momentum_main(res: dict) -> str | None:
    from momentum_score import MOM_TOP_N
    return next((k for k in res if k.startswith("前20") and k.endswith(f"取{MOM_TOP_N}")), None)


def momentum_backtest_hint(base: Path | None = None) -> str | None:
    """給月營收選股頁：動能分數版的歷史表現一句話（沒有回測結果回傳 None）。"""
    data = _momentum_data(base)
    if not data:
        return None
    s = data["summary"]
    res = s.get("結果", {})
    main = _momentum_main(res)
    if not main or MOM_CURRENT not in res:
        return None
    a, b = res[main], res[MOM_CURRENT]
    return (f"回測（{s['期間'][0]}～{s['期間'][1]}，每月換股）：{main} 年化 {a['年化報酬(%)']}%、最大回撤 "
            f"{a['最大回撤(%)(月資料)']}%；前 20 全買 年化 {b['年化報酬(%)']}%、最大回撤 {b['最大回撤(%)(月資料)']}%；"
            f"全市場等權 {a['基準年化(%)']}%。換手率約 {a['平均月換手(%)']}%／月（現行 {b['平均月換手(%)']}%）。"
            "詳見側邊欄「回測結果：月營收選股」最下方")


def _render_momentum_section():
    data = _momentum_data()
    if not data:
        return
    s = data["summary"]
    res = s.get("結果", {})
    st.subheader("動能分數版（前 20 依分數再挑）")
    st.caption(f"期間 {s['期間'][0]} ～ {s['期間'][1]}，換股 {s.get('換股次數', '')} 次。選股：{s.get('選股', '')}。"
               f"{s.get('說明', '')}。動能分數＝近 60 日日 KD 高檔鈍化、週 K 向上、I 值 2／3、收盤突破 125 日價值區上緣，各 1 分。")
    cols = ["年化報酬(%)", "基準年化(%)", "年化超額(百分點)", "月超額t值", "正超額年數", "最大回撤(%)(月資料)",
            "月報酬波動(%)", "平均部位數", "空手月數", "平均月換手(%)", "年成本(%)", "2022年報酬(%)",
            "前半年化超額", "後半年化超額"]
    st.dataframe(_tbl(res, [c for c in cols if any(c in v for v in res.values())]))
    st.caption("「依分數取 N」固定持有 N 檔；「分數 ≥ k」檔數不固定、沒有入選就空手。前／後半＝把期間切成兩半各算年化超額，兩半都正才算穩。")
    C = data.get("curves")
    if C is not None and not C.empty:
        names = [c for c in C.columns if c not in ("換股日", "基準")]
        main = _momentum_main(res)
        pick = st.multiselect("淨值曲線（動能分數版）", names,
                              default=[n for n in (MOM_CURRENT, main) if n in names], key="rbt_mom_lines")
        idx = pd.to_datetime(C["換股日"])
        fig = go.Figure()
        fig.add_scatter(x=idx, y=(1 + C["基準"]).cumprod(), name=REV_BENCH,
                        line=dict(color="#898781", width=2, dash="dot"))
        for i, n in enumerate(pick):
            fig.add_scatter(x=idx, y=(1 + C[n]).cumprod(), name=n, line=dict(color=SERIES[i % len(SERIES)], width=2))
        fig.update_yaxes(type="log", title_text="淨值（起點 1，對數）")
        fig.update_layout(height=420, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified")
        legend_top(fig)
        st.plotly_chart(fig, width="stretch", key="rbt_mom_equity")
    Y = data.get("yearly")
    if Y is not None and not Y.empty:
        Y = Y.set_index(Y.columns[0])
        Y.index = Y.index.astype(str)
        st.caption("逐年超額報酬（百分點，相對全市場等權）")
        st.dataframe(Y.T)


def _equity_frame(M: pd.DataFrame, levels: list[str]) -> pd.DataFrame:
    m = M.dropna(subset=["基準報酬(%)"])
    idx = pd.to_datetime(m["下次換股日"])
    eq = {REV_BENCH: (1 + m["基準報酬(%)"] / 100).cumprod().to_numpy()}
    for lv in levels:
        eq[lv] = (1 + m[f"{lv}｜報酬(%)"] / 100).cumprod().to_numpy()
    start = pd.DataFrame({k: [1.0] for k in eq}, index=[pd.to_datetime(m["換股日"].iloc[0])])
    return pd.concat([start, pd.DataFrame(eq, index=idx)])


def display_revenue_backtest():
    st.header("🧪 策略回測：月營收選股／四條件選股")
    data = _revenue_data()
    if not data:
        st.info("找不到回測結果。回測在本機執行：\n\n"
                "`.venv-mcp\\Scripts\\python backtest_revenue.py fetch`（抓歷史月營收與現金流量表，需網路）\n\n"
                "`.venv-mcp\\Scripts\\python backtest_revenue.py run`\n\n"
                "結果寫在 `mcp_output/backtest_revenue/`；要在 Streamlit Cloud 上顯示，再執行 "
                "`.venv-mcp\\Scripts\\python publish_backtests.py` 並 commit `backtest_results/`。")
        return
    s, M = data["summary"], data.get("monthly")
    if "月調倉" not in s or M is None:
        st.warning("這次回測的交易月份不足，沒有統計。")
        return
    levels = list(s["月調倉"])
    ranked = _ranked_level(levels)
    b = s["基準(全市場等權月調倉)"]
    st.caption(f"期間 {s['期間'][0]} ～ {s['期間'][1]}，換股 {s['換股次數']} 次；股價資料庫 {s['股票池(有股價)']} 檔；"
               f"{s.get('說明', '')}；成本：{s.get('成本', '')}。基準＝同一換股日全部股票等權持有到下次換股"
               f"（年化 {b['年化報酬(%)']}%、最大回撤 {b['最大回撤(%)(月資料)']}%）。")
    if s.get("測試第④關") and s.get("現金流缺資料筆數"):
        st.warning(f"第 ④ 關有 {s['現金流缺資料筆數']} 筆候選缺現金流量表（FinMind 額度不足時未抓完，視為未通過）；"
                   "重跑 `backtest_revenue.py fetch` 補齊後再 `run`。")

    st.subheader("月調倉績效")
    cols = ["有持股月數", "平均持股檔數", "年化報酬(%)", "基準年化(%)", "年化超額(百分點)", "月超額平均(%)",
            "月超額t值", "贏過基準的月份(%)", "最大回撤(%)(月資料)", "月報酬波動(%)"]
    st.dataframe(_tbl(s["月調倉"], cols))
    st.caption("月超額 t 值約 2 以上才算明顯不是運氣；四條件平均持股很少，數字波動大。")

    pick = st.multiselect("淨值曲線", levels, default=[lv for lv in (levels[0], ranked) if lv],
                          key="rbt_levels")
    eq = _equity_frame(M, pick)
    fig = go.Figure()
    fig.add_scatter(x=eq.index, y=eq[REV_BENCH], name=REV_BENCH, line=dict(color="#898781", width=2, dash="dot"))
    for i, lv in enumerate(pick):
        fig.add_scatter(x=eq.index, y=eq[lv], name=lv, line=dict(color=SERIES[i % len(SERIES)], width=2))
    log = st.toggle("對數座標", value=True, key="rbt_log")
    fig.update_yaxes(type="log" if log else "linear", title_text="淨值（起點 1）")
    fig.update_layout(height=420, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified")
    legend_top(fig)
    st.plotly_chart(fig, width="stretch", key="rbt_equity")

    st.subheader("逐年報酬（%）")
    yt = pd.DataFrame(s["逐年報酬(%)"]).T
    yt.index = yt.index.astype(str)
    st.dataframe(yt[["基準", *levels]])
    if pick:
        fig = go.Figure()
        fig.add_bar(x=yt.index, y=yt["基準"], name=REV_BENCH, marker_color=NEUTRAL_COLOR)
        for i, lv in enumerate(pick):
            fig.add_bar(x=yt.index, y=yt[lv], name=lv, marker_color=SERIES[i % len(SERIES)])
        fig.update_layout(barmode="group", height=340, margin=dict(l=10, r=10, t=30, b=10), yaxis_title="%")
        legend_top(fig)
        st.plotly_chart(fig, width="stretch", key="rbt_year")

    st.subheader("穩健性")
    st.dataframe(_tbl(s.get("穩健性", {})))
    st.caption("月超額 95% 區間：月超額報酬 bootstrap 重抽 2,000 次；區間不含 0 才算穩定。"
               "「拿掉最好1%」：去掉 60 日超額最好的 1% 入選股，檢查是不是靠少數大漲股撐起來。")

    es = s.get("持有期與出場")
    if es:
        st.subheader("持有期與出場")
        st.caption(f"選股：{es['選股']}；{es['比較期間']}。{es['說明']}。")
        st.dataframe(_tbl(es["結果"]))
        st.caption("持有 N 個月＝每月買一批、每批占資金 1/N（重疊持有）；緩衝＝已持有的只要仍在前 40 名就續抱，跌出才賣。")

    if s.get("固定持有"):
        st.subheader("每筆入選固定持有 20／60 日")
        st.dataframe(_tbl(s["固定持有"]))
        st.caption("換股日開盤進場、含來回成本；超額＝減去同日全市場等權買進持有同樣天數。平均遠高於中位數＝報酬集中在少數大漲股。")

    if s.get("大盤狀態"):
        st.subheader("依大盤狀態（換股日前一交易日）")
        idx = st.radio("大盤指數", list(s["大盤狀態"]), horizontal=True, key="rbt_idx")
        st.dataframe(pd.DataFrame(s["大盤狀態"][idx]).T)

    _render_momentum_section()

    P = data.get("picks")
    if P is not None and not P.empty:
        with st.expander("每月入選明細"):
            months = sorted(P["資料月份"].unique(), reverse=True)
            ym = st.selectbox("資料月份", months, format_func=lambda v: f"{v // 100}/{v % 100:02d}", key="rbt_ym")
            lv = st.selectbox("策略", levels, index=levels.index(ranked) if ranked else 0, key="rbt_pick_lv")
            g = P[(P["資料月份"] == ym) & P[lv].astype(bool)]
            cols = ["代碼", "名稱", "換股日", "最弱月超越前高(%)", "年增(%)", "均量20(張)", "可交易",
                    "持有到下次換股(%)", "持有20日(%)", "持有60日(%)"]
            st.dataframe(g[[c for c in cols if c in g.columns]], hide_index=True)
