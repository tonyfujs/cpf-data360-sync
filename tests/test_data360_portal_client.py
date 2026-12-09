"""Tests for cpf_sync/data360_portal_client.py using a fake HTTP session (no network)."""

import json

import pandas as pd
import pytest
import requests

from cpf_sync.data360_client import normalize_observations
from cpf_sync.data360_portal_client import (
    PORTAL_DATA_URL,
    fetch_portal_observations,
    legacy_period,
    series_to_rows,
)

BOM = b"\xef\xbb\xbf"


class _Resp:
    """A response as the portal sends it: raw bytes, read through ``.content``."""

    def __init__(self, body, status=200, bom=True):
        self.content = (BOM if bom else b"") + json.dumps(body).encode("utf-8")
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error")


class _Session:
    def __init__(self, body, status=200, bom=True):
        self.resp = _Resp(body, status, bom)
        self.calls = []
        self.timeouts = []

    def get(self, url, params=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params)})
        self.timeouts.append(timeout)
        return self.resp


def _series(ref, periods, values, **codes):
    """One portal series, with the code columns every database tested carries."""
    return {
        "DATABASE_ID": "DB", "INDICATOR": "IND", "REF_AREA": ref, "FREQ": "A",
        "SEX": "_T", "AGE": "_T", "URBANISATION": "_T", "UNIT_MEASURE": "PT",
        "COMP_BREAKDOWN_1": "_Z", "COMP_BREAKDOWN_2": "_Z", "COMP_BREAKDOWN_3": "_Z",
        "UNIT_TYPE": None, "UNIT_MULT": 0, "DECIMALS": "2", "AGG_METHOD": "_Z",
        "OBS_CONF": "PU", "OBS_STATUS": "A",
        **codes,
        "range": f"{periods[0]} - {periods[-1]}" if periods else "2006 - 2026",
        "data": {"xAxis": periods, "yAxis": values},
    }


# ── series_to_rows ──────────────────────────────────────────────────────────

def test_each_observation_becomes_a_row_with_its_series_codes():
    df = series_to_rows([
        _series("AAA", ["2020", "2021"], ["1.5", "2.5"], UNIT_MEASURE="PT_GDP"),
        _series("BBB", ["2020"], ["9"], UNIT_MEASURE="USD"),
    ])
    assert df[["REF_AREA", "TIME_PERIOD", "OBS_VALUE", "UNIT_MEASURE"]].values.tolist() == [
        ["AAA", "2020", "1.5", "PT_GDP"],
        ["AAA", "2021", "2.5", "PT_GDP"],
        ["BBB", "2020", "9", "USD"],
    ]
    assert "range" not in df.columns and "data" not in df.columns


def test_periods_without_an_observation_are_dropped():
    # The portal pads a series to the shared period axis with nulls.
    df = series_to_rows([_series("AAA", ["2019", "2020", "2021"], [None, "2", None])])
    assert df[["TIME_PERIOD", "OBS_VALUE"]].values.tolist() == [["2020", "2"]]


def test_series_with_empty_axes_give_no_rows():
    # Seen live for WB_ES_M_IN12: series listed, no periods.
    assert series_to_rows([_series("AAA", [], [])]).empty


def test_no_series_gives_an_empty_frame():
    assert series_to_rows([]).empty


def test_axes_of_different_lengths_raise():
    with pytest.raises(ValueError):
        series_to_rows([_series("AAA", ["2020", "2021"], ["1"])])


# ── legacy_period ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("portal,expected", [
    ("2001-JAN", "2001-01-01"), ("2001-APR", "2001-04-01"), ("2019-DEC", "2019-12-01"),
    ("2020", "2020"), ("2006-Q1", "2006-Q1"), ("2019-01-01", "2019-01-01"),
    ("2001-XYZ", "2001-XYZ"),       # three letters, not a month: left alone
])
def test_legacy_period(portal, expected):
    assert legacy_period(portal) == expected


def test_monthly_periods_reach_the_rows_in_the_legacy_form():
    df = series_to_rows([_series("AAA", ["2001-MAR", "2001-APR"], ["1", "2"], FREQ="M")])
    assert df["TIME_PERIOD"].tolist() == ["2001-03-01", "2001-04-01"]


# ── fetch_portal_observations ───────────────────────────────────────────────

def test_fetch_parses_a_body_that_starts_with_a_bom():
    sess = _Session([_series("AAA", ["2020"], ["1.5"])], bom=True)
    df = fetch_portal_observations("DB", "IND", session=sess)
    assert df[["REF_AREA", "TIME_PERIOD", "OBS_VALUE"]].values.tolist() == [["AAA", "2020", "1.5"]]


def test_fetch_parses_a_body_without_a_bom():
    sess = _Session([_series("AAA", ["2020"], ["1.5"])], bom=False)
    assert len(fetch_portal_observations("DB", "IND", session=sess)) == 1


def test_fetch_sends_the_portal_parameters_to_the_portal_url():
    sess = _Session([])
    fetch_portal_observations("WB_WDI", "WB_WDI_SP_POP_TOTL", session=sess)
    assert sess.calls == [{
        "url": PORTAL_DATA_URL,
        "params": {"database_id": "WB_WDI", "indicator_id": "WB_WDI_SP_POP_TOTL"},
    }]


def test_fetch_passes_the_time_window_through():
    sess = _Session([])
    fetch_portal_observations("DB", "IND", time_from=2001, time_to=2024, session=sess)
    assert sess.calls[0]["params"]["timePeriodFrom"] == 2001
    assert sess.calls[0]["params"]["timePeriodTo"] == 2024


def test_fetch_waits_longer_than_the_slowest_first_byte_seen():
    # findings #11: FP_TAX_REV took up to 165 s before its first byte.
    sess = _Session([])
    fetch_portal_observations("DB", "IND", session=sess)
    assert sess.timeouts[0] > 165


def test_fetch_uses_the_given_base_url():
    sess = _Session([])
    fetch_portal_observations("DB", "IND", session=sess, base_url="https://example.org/data")
    assert sess.calls[0]["url"] == "https://example.org/data"


def test_unknown_indicator_gives_an_empty_frame():
    # The portal answers 200 [] for an indicator it does not know.
    assert fetch_portal_observations("DB", "NOPE", session=_Session([])).empty


def test_http_error_raises():
    # The portal answers 417 for an unknown database_id.
    sess = _Session({"code": "EA500001", "message": "Data retrieval failed."}, status=417)
    with pytest.raises(requests.HTTPError, match="417"):
        fetch_portal_observations("NOPE_DB", "IND", session=sess)


def test_body_that_is_not_a_list_of_series_raises():
    # What the legacy endpoint returns, should base_url name it by mistake.
    sess = _Session({"count": 0, "value": []})
    with pytest.raises(ValueError, match="not a list of series"):
        fetch_portal_observations("DB", "IND", session=sess)


# ── parity with the legacy rows ─────────────────────────────────────────────
# The same observations, as each API returns them, must normalise identically.

def _legacy(ref, period, value, **dims):
    return {"REF_AREA": ref, "TIME_PERIOD": period, "OBS_VALUE": value, **dims}


def test_portal_series_normalise_like_the_legacy_rows():
    legacy = pd.DataFrame([
        _legacy("AAA", "2019", "10", SEX="_T"), _legacy("AAA", "2020", "12", SEX="_T"),
        _legacy("AAA", "2019", "9", SEX="F"),
        _legacy("BBB", "2020", "7", SEX="_T"),
    ])
    portal = series_to_rows([
        _series("AAA", ["2019", "2020"], ["10", "12"], SEX="_T"),
        _series("AAA", ["2019", "2020"], ["9", None], SEX="F"),
        _series("BBB", ["2019", "2020"], [None, "7"], SEX="_T"),
    ])
    out = normalize_observations(portal, "ind")
    pd.testing.assert_frame_equal(out, normalize_observations(legacy, "ind"))
    assert out[["country_code", "year", "value"]].values.tolist() == [
        ["AAA", 2019, 10.0], ["AAA", 2020, 12.0], ["BBB", 2020, 7.0],
    ]


def test_most_recent_picks_the_latest_month_of_portal_data():
    # As text, "2018-SEP" sorts after every other month name; the latest month
    # of 2018 here is December.
    months = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
              "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
    portal = series_to_rows([_series(
        "AAA", [f"2018-{m}" for m in months], [str(k) for k in range(1, 13)], FREQ="M",
    )])
    out = normalize_observations(portal, "food_price_inflation", most_recent=True)
    assert out["value"].tolist() == [12.0]
