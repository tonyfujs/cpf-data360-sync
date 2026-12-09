"""
data360_portal_client.py
========================
Layer 1 – HTTP client for the data endpoint of the World Bank Data360 Portal
API, the replacement for the endpoint ``data360_client`` reads (see
``docs/data360-portal-api.yaml``).

The endpoint returns one series per economy and dimension combination::

    GET https://data360api.worldbank.org/data360/portal/v1/data
        ?database_id=WB_WDI&indicator_id=WB_WDI_AG_YLD_CREL_KG

    -> [{REF_AREA, UNIT_MEASURE, SEX, ..., "range": "1961 - 2024",
         "data": {"xAxis": ["1961", ...], "yAxis": ["924.11", null, ...]}}, ...]

``fetch_portal_observations`` turns that into the rows
``data360_client.fetch_indicator_observations`` returns (``REF_AREA``,
``TIME_PERIOD``, ``OBS_VALUE`` and the code columns), so everything after the
fetch, ``normalize_observations`` first, is shared by both backends.

Notes learned from probing the live API (``docs/data360-portal-api-findings.md``):
  * The body starts with a UTF-8 BOM, which ``Response.json()`` rejects.
  * The array is not paginated: every series comes in one response.
  * ``yAxis`` holds ``null`` where a series has no observation for a period;
    the other endpoint has no row there.
  * Monthly periods are ``2001-APR``; the other endpoint sends ``2001-04-01``.
    Annual (``2020``) and quarterly (``2006-Q1``) periods are the same on both.
  * The time window applies only when both ends are given (the same holds for
    the other endpoint).
  * An unknown ``indicator_id`` returns ``200 []``; an unknown ``database_id``
    returns ``417``.
"""
from __future__ import annotations

import json
import re

import pandas as pd

PORTAL_DATA_URL = "https://data360api.worldbank.org/data360/portal/v1/data"
# Seconds to wait for the response to start. The largest indicator took up to
# 165 s before its first byte (findings #11); build_session retries a timeout.
PORTAL_TIMEOUT = 300

_MONTHS = {
    name: f"{number:02d}"
    for number, name in enumerate(
        ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
         "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"),
        start=1,
    )
}
_MONTH_PERIOD = re.compile(r"(\d{4})-([A-Z]{3})")


def legacy_period(period: str) -> str:
    """
    A portal period in the form ``data360_client``'s endpoint uses: a month
    ``2001-APR`` becomes ``2001-04-01``; any other period is returned as is.
    Month names do not sort as text, which ``most_recent`` relies on.
    """
    match = _MONTH_PERIOD.fullmatch(period)
    if match and match[2] in _MONTHS:
        return f"{match[1]}-{_MONTHS[match[2]]}-01"
    return period


def series_to_rows(series: list[dict]) -> pd.DataFrame:
    """
    One row per observation: the series' code columns plus ``TIME_PERIOD``
    (``legacy_period``) and ``OBS_VALUE``. Periods with no observation (``null``)
    are left out. Raises ``ValueError`` when a series' ``xAxis`` and ``yAxis``
    differ in length.

    The rows are built by exploding a frame of the series, not as one dict per
    observation: a large indicator holds two million observations, in one
    response of over 100 MB.
    """
    if not series:
        return pd.DataFrame()
    frame = pd.DataFrame(series)
    data = frame.pop("data")
    frame = frame.drop(columns="range", errors="ignore")
    frame["TIME_PERIOD"] = [entry["xAxis"] for entry in data]
    frame["OBS_VALUE"] = [entry["yAxis"] for entry in data]
    # Raises ValueError when the two axes of a series differ in length. A series
    # with empty axes becomes one row without a value, dropped just below.
    rows = frame.explode(["TIME_PERIOD", "OBS_VALUE"], ignore_index=True)
    rows = rows[rows["OBS_VALUE"].notna()].reset_index(drop=True)
    rows["TIME_PERIOD"] = rows["TIME_PERIOD"].map(legacy_period)
    return rows


def fetch_portal_observations(
    dataset_id: str,
    indicator_id: str,
    *,
    time_from: int | None = None,
    time_to: int | None = None,
    session=None,
    base_url: str = PORTAL_DATA_URL,
    timeout: int = PORTAL_TIMEOUT,
) -> pd.DataFrame:
    """
    Fetch all observation rows for one indicator from the Portal API.

    Same contract as ``data360_client.fetch_indicator_observations``: a raw
    DataFrame of observation rows, empty when the indicator has no data. Raises
    ``requests`` errors on HTTP failure and ``ValueError`` when the body is not
    a list of series (the caller isolates per-indicator failures).
    """
    import requests

    sess = session or requests.Session()
    params = {"database_id": dataset_id, "indicator_id": indicator_id}
    if time_from is not None:
        params["timePeriodFrom"] = time_from
    if time_to is not None:
        params["timePeriodTo"] = time_to

    resp = sess.get(base_url, params=params, timeout=timeout)
    resp.raise_for_status()
    series = json.loads(resp.content.decode("utf-8-sig"))
    if not isinstance(series, list):
        raise ValueError(
            f"Portal API response is not a list of series, got {type(series).__name__}"
        )
    return series_to_rows(series)
