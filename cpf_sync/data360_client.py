"""
data360_client.py
=================
Layer 1 – HTTP client for the World Bank Data360 data API.

The data endpoint returns SDMX-flavoured observation rows::

    GET https://data360api.worldbank.org/data360/data
        ?DATABASE_ID=WB_WDI&INDICATOR=WB_WDI_AG_YLD_CREL_KG
        &timePeriodFrom=2001&timePeriodTo=2024&skip=<offset>

    -> {"count": <total>, "value": [{REF_AREA, TIME_PERIOD, OBS_VALUE, ...}, ...]}

Notes learned from probing the live API:
  * ``OBS_VALUE`` and ``TIME_PERIOD`` are **strings**; cast them.
  * ``TIME_PERIOD`` can be a year (``"2019"``) or a date (monthly series such as
    food-price inflation return ``"2019-01-01"``) — we reduce to the year.
  * Disaggregation dims (SEX/AGE/URBANISATION, COMP_BREAKDOWN_1..3) mark totals
    with ``_T`` / ``_Z``, but some series carry a single non-total constant
    (e.g. stunting's ``COMP_BREAKDOWN_1 == UNICEF_DW_CLUSTER_1``) that must be
    kept — so we only drop a dimension when a total value co-exists with others.
  * Pagination is by ``skip`` offset; the response ``count`` is the grand total.
"""
from __future__ import annotations

import pandas as pd

DATA_URL = "https://data360api.worldbank.org/data360/data"

TIDY_COLUMNS = ["indicator_short", "country_code", "year", "value"]

# dimension -> the value that means "total / not-applicable" for that dimension.
_TOTAL_VALUE = {
    "SEX": "_T",
    "AGE": "_T",
    "URBANISATION": "_T",
    "COMP_BREAKDOWN_1": "_Z",
    "COMP_BREAKDOWN_2": "_Z",
    "COMP_BREAKDOWN_3": "_Z",
}

# Safety cap so a misbehaving `count`/`skip` can never loop forever.
_MAX_PAGES = 1000


def fetch_indicator_observations(
    dataset_id: str,
    indicator_id: str,
    *,
    time_from: int | None = None,
    time_to: int | None = None,
    session=None,
    base_url: str = DATA_URL,
    timeout: int = 60,
) -> pd.DataFrame:
    """
    Fetch all observation rows for one indicator, following ``skip`` pagination.

    Returns a raw DataFrame of the API ``value`` rows (all columns as returned);
    empty DataFrame when the indicator has no data. Raises ``requests`` errors on
    HTTP failure (the caller isolates per-indicator failures).
    """
    import requests

    sess = session or requests.Session()
    params = {"DATABASE_ID": dataset_id, "INDICATOR": indicator_id}
    if time_from is not None:
        params["timePeriodFrom"] = time_from
    if time_to is not None:
        params["timePeriodTo"] = time_to

    rows: list[dict] = []
    skip = 0
    for _ in range(_MAX_PAGES):
        resp = sess.get(base_url, params={**params, "skip": skip}, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        batch = payload.get("value") or []
        if not batch:
            break
        rows.extend(batch)
        count = payload.get("count", len(rows))
        if len(rows) >= count:
            break
        skip += len(batch)

    return pd.DataFrame(rows)


def filter_total_disaggregation(df: pd.DataFrame) -> pd.DataFrame:
    """
    Keep only total rows across disaggregation dimensions.

    For each dimension, if its "total" marker (``_T`` for SEX/AGE/URBANISATION,
    ``_Z`` for COMP_BREAKDOWN_*) is present *alongside other values*, keep only
    the total rows. A dimension that holds a single constant value (total or not)
    is left untouched — that constant is the series itself, not a breakdown.
    """
    if df.empty:
        return df
    out = df
    for dim, total in _TOTAL_VALUE.items():
        if dim not in out.columns:
            continue
        present = set(out[dim].dropna().unique())
        if total in present and len(present) > 1:
            out = out[out[dim] == total]
    return out


def _period_to_year(period) -> float:
    """Reduce a TIME_PERIOD ('2019', '2019-01', '2019-01-01') to its year."""
    return pd.to_numeric(str(period)[:4], errors="coerce")


def normalize_observations(df: pd.DataFrame, short_name: str) -> pd.DataFrame:
    """
    Turn raw Data360 rows into the tidy contract
    ``[indicator_short, country_code, year(int), value(float)]``.

    Steps: filter to total disaggregation, cast TIME_PERIOD→year and
    OBS_VALUE→float, drop rows with no year/value, then collapse duplicate
    ``(country_code, year)`` by mean (this folds monthly series to an annual
    mean and averages any residual breakdown rows, mirroring Excel AVERAGEIFS).
    """
    if df.empty:
        return pd.DataFrame(columns=TIDY_COLUMNS)

    df = filter_total_disaggregation(df)
    out = pd.DataFrame({
        "indicator_short": short_name,
        "country_code": df["REF_AREA"].astype(str),
        "year": df["TIME_PERIOD"].map(_period_to_year),
        "value": pd.to_numeric(df["OBS_VALUE"], errors="coerce"),
    })
    out = out.dropna(subset=["year", "value"])
    if out.empty:
        return pd.DataFrame(columns=TIDY_COLUMNS)
    out["year"] = out["year"].astype(int)
    out = out.groupby(
        ["indicator_short", "country_code", "year"], as_index=False
    )["value"].mean()
    return out[TIDY_COLUMNS]
