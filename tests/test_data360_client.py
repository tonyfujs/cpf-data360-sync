"""Tests for cpf_sync/data360_client.py using a fake HTTP session (no network)."""

import numpy as np
import pandas as pd
import pytest

from cpf_sync.data360_client import (
    TIDY_COLUMNS,
    fetch_indicator_observations,
    filter_total_disaggregation,
    normalize_observations,
)


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class _PagingSession:
    """Returns `rows` in pages of `page_size`, honouring the `skip` param."""

    def __init__(self, rows, page_size, count=None):
        self.rows = rows
        self.page_size = page_size
        self.count = len(rows) if count is None else count
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(dict(params))
        skip = params.get("skip", 0)
        page = self.rows[skip: skip + self.page_size]
        return _Resp({"count": self.count, "value": page})


def _obs(ref, period, value, **dims):
    row = {"REF_AREA": ref, "TIME_PERIOD": period, "OBS_VALUE": value}
    row.update(dims)
    return row


# ── fetch_indicator_observations ────────────────────────────────────────────

def test_pagination_follows_skip():
    rows = [_obs("AAA", "2018", "1"), _obs("BBB", "2018", "2"), _obs("CCC", "2018", "3")]
    sess = _PagingSession(rows, page_size=2)
    df = fetch_indicator_observations("DB", "IND", session=sess)
    assert len(df) == 3
    assert [c["skip"] for c in sess.calls] == [0, 2]           # two pages
    assert sess.calls[0]["DATABASE_ID"] == "DB"


def test_time_params_passed_through():
    sess = _PagingSession([_obs("AAA", "2018", "1")], page_size=100)
    fetch_indicator_observations("DB", "IND", time_from=2001, time_to=2024, session=sess)
    assert sess.calls[0]["timePeriodFrom"] == 2001
    assert sess.calls[0]["timePeriodTo"] == 2024


def test_empty_value_returns_empty_frame():
    sess = _PagingSession([], page_size=100)
    df = fetch_indicator_observations("DB", "IND", session=sess)
    assert df.empty


# ── filter_total_disaggregation ─────────────────────────────────────────────

def test_filter_drops_non_total_sex_when_total_present():
    df = pd.DataFrame([
        _obs("IND", "2015", "10", SEX="_T"),
        _obs("IND", "2015", "9", SEX="F"),
        _obs("IND", "2015", "11", SEX="M"),
    ])
    out = filter_total_disaggregation(df)
    assert set(out["SEX"]) == {"_T"}
    assert len(out) == 1


def test_filter_keeps_single_constant_breakdown():
    # A single non-_Z constant IS the series (e.g. stunting cluster) — keep it.
    df = pd.DataFrame([
        _obs("IND", "2015", "10", COMP_BREAKDOWN_1="UNICEF_DW_CLUSTER_1"),
        _obs("IND", "2016", "11", COMP_BREAKDOWN_1="UNICEF_DW_CLUSTER_1"),
    ])
    out = filter_total_disaggregation(df)
    assert len(out) == 2


def test_filter_empty_frame_is_noop():
    assert filter_total_disaggregation(pd.DataFrame()).empty


# ── normalize_observations ──────────────────────────────────────────────────

def test_normalize_casts_and_shapes():
    df = pd.DataFrame([_obs("AAA", "2018", "10.5"), _obs("BBB", "2019", "20")])
    out = normalize_observations(df, "cereal_yield")
    assert list(out.columns) == TIDY_COLUMNS
    assert out["year"].dtype == np.int64 or out["year"].dtype == int
    assert out["value"].dtype == float
    assert set(out["indicator_short"]) == {"cereal_yield"}
    assert out.loc[out.country_code == "AAA", "value"].iloc[0] == pytest.approx(10.5)


def test_normalize_parses_year_from_date_period():
    df = pd.DataFrame([_obs("AAA", "2018-01-01", "1"), _obs("AAA", "2018-02-01", "3")])
    out = normalize_observations(df, "food_price_inflation")
    # Two months of 2018 collapse to one annual mean.
    assert len(out) == 1
    assert out["year"].iloc[0] == 2018
    assert out["value"].iloc[0] == pytest.approx(2.0)


def test_normalize_collapses_country_year_duplicates_by_mean():
    df = pd.DataFrame([_obs("AAA", "2018", "10"), _obs("AAA", "2018", "20")])
    out = normalize_observations(df, "ind")
    assert len(out) == 1
    assert out["value"].iloc[0] == pytest.approx(15.0)


def test_normalize_drops_unparseable_values():
    df = pd.DataFrame([_obs("AAA", "2018", "nan"), _obs("BBB", "2019", "5")])
    out = normalize_observations(df, "ind")
    assert set(out["country_code"]) == {"BBB"}


def test_normalize_empty_returns_empty_with_columns():
    out = normalize_observations(pd.DataFrame(), "ind")
    assert out.empty and list(out.columns) == TIDY_COLUMNS
