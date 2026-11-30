"""月營收快照（data/mops_revenue/）與 MOPS 連不上時的退回 — 不連網。"""
from datetime import date

import pandas as pd
import pytest

import revenue_screener as rs


def _snap_df(ym, codes=("2330", "0050")):
    return pd.DataFrame({"code": list(codes), "name": ["甲", "乙"][:len(codes)], "revenue": [1e9] * len(codes),
                         "rev_prev_month": [9e8] * len(codes), "rev_last_year": [8e8] * len(codes),
                         "mom": [11.1] * len(codes), "yoy": [25.0] * len(codes), "market": ["上市"] * len(codes),
                         "ym": [ym] * len(codes)})


def test_snapshot_used_before_live(tmp_path, monkeypatch):
    pd.concat([_snap_df(202609), _snap_df(202610)]).to_csv(tmp_path / "2026.csv.gz", index=False)
    monkeypatch.setattr(rs, "SNAPSHOT_DIR", tmp_path)
    rs._snap_cache.clear()
    rs.fetch_mops_month.cache_clear()
    calls = []
    monkeypatch.setattr(rs, "fetch_mops_month_live", lambda y, m: calls.append((y, m)) or pd.DataFrame())
    got = rs.fetch_mops_month(2026, 10)
    assert list(got["code"]) == ["2330", "0050"] and calls == []
    assert pd.api.types.is_string_dtype(got["code"])          # pandas 2 是 object、pandas 3 是 str；開頭的 0 要保留
    assert rs.fetch_mops_month(2026, 11).empty and calls == [(2026, 11)]       # 快照沒有 → 即時抓
    monkeypatch.setenv("MOPS_SNAPSHOT", "0")
    assert rs.snapshot_month(2026, 10) is None
    rs.fetch_mops_month.cache_clear()


def test_find_latest_month_falls_back_when_mops_unreachable(monkeypatch):
    def fake(y, m):
        if (y, m) == (2026, 11):
            raise rs.ScreenerError("SSLError handshake failure")
        return _snap_df(y * 100 + m)
    monkeypatch.setattr(rs, "fetch_mops_month", fake)
    notes = []
    assert rs.find_latest_month(date(2026, 12, 5), notes=notes) == 202610
    assert "2026/11" in notes[0] and "2026/10" in notes[0]


def test_find_latest_month_raises_when_everything_fails(monkeypatch):
    def fake(y, m):
        raise rs.ScreenerError(f"連不上 {y}/{m}")
    monkeypatch.setattr(rs, "fetch_mops_month", fake)
    with pytest.raises(rs.ScreenerError, match="連不上 2026/11"):
        rs.find_latest_month(date(2026, 12, 5))


def test_should_be_published():
    assert not rs.should_be_published(2026, 11, date(2026, 12, 12))
    assert rs.should_be_published(2026, 11, date(2026, 12, 13))
    assert rs.should_be_published(2026, 12, date(2027, 1, 13))
