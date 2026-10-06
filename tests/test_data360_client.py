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


# ── several series per country and period ───────────────────────────────────
# Shapes from the Infrastructure indicators: a _T total next to its parts,
# two units, and a raw value / score / rank triple.

_TOTAL_AND_PARTS = [_obs("AAA", "2018", "100", COMP_BREAKDOWN_1="_T")] + [
    _obs("AAA", "2018", "10", COMP_BREAKDOWN_1=f"UNDRR_C2_{k}") for k in range(7)
]
_TWO_UNITS = [
    _obs("AAA", "2018", "2.5", UNIT_MEASURE="PT_GDP"),
    _obs("AAA", "2018", "900", UNIT_MEASURE="USD_K_2021"),
]
_VALUE_SCORE_RANK = [
    _obs("AAA", "2018", "0.8", COMP_BREAKDOWN_1="WEF_TTDI_VAL"),
    _obs("AAA", "2018", "4", COMP_BREAKDOWN_1="WEF_TTDI_SCR"),
    _obs("AAA", "2018", "60", COMP_BREAKDOWN_1="WEF_TTDI_RNK"),
]
_SERIES_CASES = [
    (_TOTAL_AND_PARTS, {"COMP_BREAKDOWN_1": "_T"}, 100.0),
    (_TWO_UNITS, {"UNIT_MEASURE": "PT_GDP"}, 2.5),
    (_VALUE_SCORE_RANK, {"COMP_BREAKDOWN_1": "WEF_TTDI_SCR"}, 4.0),
]


@pytest.mark.parametrize("rows,dimensions,expected", _SERIES_CASES)
def test_several_series_raise_without_dimensions(rows, dimensions, expected):
    dim = next(iter(dimensions))
    with pytest.raises(ValueError, match=rf"several series per country and period \({dim}: "):
        normalize_observations(pd.DataFrame(rows), "ind")


@pytest.mark.parametrize("rows,dimensions,expected", _SERIES_CASES)
def test_dimensions_select_one_series(rows, dimensions, expected):
    out = normalize_observations(pd.DataFrame(rows), "ind", dimensions=dimensions)
    assert len(out) == 1
    assert out["value"].iloc[0] == pytest.approx(expected)


def test_two_dimensions_select_one_series():
    rows = pd.DataFrame([
        _obs("AAA", "2018", value, UNIT_MEASURE=unit, COMP_BREAKDOWN_1=part)
        for unit, part, value in [
            ("DT", "_T", "120"), ("PS", "_T", "100"), ("10P5PS", "_T", "1.2"),
            ("10P5PS", "UNDRR_DT", "1.0"), ("10P5PS", "UNDRR_MPS", "0.2"),
        ]
    ])
    out = normalize_observations(
        rows, "ind", dimensions={"UNIT_MEASURE": "10P5PS", "COMP_BREAKDOWN_1": "_T"},
    )
    assert len(out) == 1 and out["value"].iloc[0] == pytest.approx(1.2)
    # Fixing the unit alone still leaves the deaths / missing / total breakdown.
    with pytest.raises(ValueError, match=r"\(COMP_BREAKDOWN_1: UNDRR_DT, UNDRR_MPS, _T\)"):
        normalize_observations(rows, "ind", dimensions={"UNIT_MEASURE": "10P5PS"})


def test_dimension_not_in_data_raises():
    with pytest.raises(ValueError, match="dimension UNIT_MEASURE is not in the data"):
        normalize_observations(
            pd.DataFrame([_obs("AAA", "2018", "1")]), "ind", dimensions={"UNIT_MEASURE": "PT_GDP"},
        )


def test_dimension_code_without_rows_raises():
    with pytest.raises(ValueError, match="no rows with UNIT_MEASURE=PCT; codes present: PT_GDP, USD_K_2021"):
        normalize_observations(pd.DataFrame(_TWO_UNITS), "ind", dimensions={"UNIT_MEASURE": "PCT"})


def test_selection_runs_before_the_total_filter():
    df = pd.DataFrame([
        _obs("AAA", "2018", "10", SEX="_T"),
        _obs("AAA", "2018", "9", SEX="F"),
        _obs("AAA", "2018", "11", SEX="M"),
    ])
    out = normalize_observations(df, "ind", dimensions={"SEX": "F"})
    assert out["value"].iloc[0] == pytest.approx(9.0)


def test_missing_dimension_value_counts_as_a_series():
    df = pd.DataFrame([
        _obs("AAA", "2018", "2.5", UNIT_MEASURE="PT_GDP"),
        _obs("AAA", "2018", "900", UNIT_MEASURE=None),
    ])
    with pytest.raises(ValueError, match=r"UNIT_MEASURE: \(missing\), PT_GDP"):
        normalize_observations(df, "ind")


def test_series_without_values_do_not_count():
    df = pd.DataFrame([
        _obs("AAA", "2018", "4", COMP_BREAKDOWN_1="WEF_TTDI_SCR"),
        _obs("AAA", "2018", None, COMP_BREAKDOWN_1="WEF_TTDI_RNK"),
    ])
    assert normalize_observations(df, "ind")["value"].iloc[0] == pytest.approx(4.0)


def test_rows_differing_only_in_attributes_are_averaged():
    df = pd.DataFrame([
        _obs("AAA", "2018", "10", UNIT_MEASURE="PT", OBS_STATUS="A"),
        _obs("AAA", "2018", "20", UNIT_MEASURE="PT", OBS_STATUS="E"),
    ])
    assert normalize_observations(df, "ind")["value"].iloc[0] == pytest.approx(15.0)


# ── most_recent ─────────────────────────────────────────────────────────────

def test_most_recent_keeps_each_years_latest_month():
    rows = [_obs("AAA", f"2018-{m:02d}-01", str(m)) for m in range(1, 13)]
    rows += [_obs("AAA", "2019-01-01", "50"), _obs("AAA", "2019-02-01", "60")]
    df = pd.DataFrame(rows)
    out = normalize_observations(df, "food_price_inflation", most_recent=True)
    assert out.set_index("year")["value"].to_dict() == {2018: 12.0, 2019: 60.0}
    # Without the flag the months average out.
    out = normalize_observations(df, "food_price_inflation")
    assert out.set_index("year")["value"].to_dict() == {2018: 6.5, 2019: 55.0}


def test_most_recent_skips_a_latest_month_without_value():
    df = pd.DataFrame([_obs("AAA", "2018-11-01", "11"), _obs("AAA", "2018-12-01", "nan")])
    out = normalize_observations(df, "ind", most_recent=True)
    assert out["value"].iloc[0] == pytest.approx(11.0)


def test_most_recent_leaves_annual_data_unchanged():
    df = pd.DataFrame([_obs("AAA", "2018", "1"), _obs("AAA", "2019", "2"), _obs("BBB", "2019", "3")])
    pd.testing.assert_frame_equal(
        normalize_observations(df, "ind", most_recent=True),
        normalize_observations(df, "ind"),
    )
