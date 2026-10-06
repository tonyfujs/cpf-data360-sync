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
    food-price inflation return ``"2019-01-01"``) — we reduce to the year: the
    year's mean, or its latest period for a ``most_recent`` indicator.
  * Disaggregation dims (SEX/AGE/URBANISATION, COMP_BREAKDOWN_1..3) mark totals
    with ``_T`` / ``_Z``, but some series carry a single non-total constant
    (e.g. stunting's ``COMP_BREAKDOWN_1 == UNICEF_DW_CLUSTER_1``) that must be
    kept — so we only drop a dimension when a total value co-exists with others.
  * Some indicators hold several series per country and period that no total
    marker resolves (UNIT_MEASURE variants, COMP_BREAKDOWN codes, a ``_T`` total
    next to its parts): the selection YAML's ``dimensions`` picks one, and an
    indicator that still has several is rejected rather than averaged.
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

# The dimensions that tell series apart. A theme file's `dimensions` may fix any
# of them (cpf-indicator-selection's schema lists the same seven); an indicator
# still varying in one per country and period is rejected.
SERIES_DIMENSIONS = ("UNIT_MEASURE", *_TOTAL_VALUE)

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


def select_dimensions(df: pd.DataFrame, dimensions: dict[str, str]) -> pd.DataFrame:
    """
    Keep only the rows with the given code in each given dimension (a theme
    file's ``dimensions``), one dimension at a time. Raises ``ValueError`` when a
    dimension is not in the data or no row left has its code, naming the codes
    present.
    """
    for dim, code in dimensions.items():
        if dim not in df.columns:
            raise ValueError(f"dimension {dim} is not in the data")
        kept = df[df[dim] == code]
        if kept.empty:
            raise ValueError(f"no rows with {dim}={code}; codes present: {_codes(df[dim])}")
        df = kept
    return df


def check_single_series(df: pd.DataFrame) -> None:
    """
    Raise ``ValueError`` when a country and period still has several series:
    rows that differ in a ``SERIES_DIMENSIONS`` column (a missing value counts as
    a code). Averaging them would mix units, scores with ranks, or totals with
    their parts. Rows that differ only in attribute columns are not series.
    """
    dims = [d for d in SERIES_DIMENSIONS if d in df.columns]
    if not dims or df.empty:
        return
    n_codes = df.groupby(["REF_AREA", "TIME_PERIOD"])[dims].nunique(dropna=False).max()
    varying = [d for d in dims if n_codes[d] > 1]
    if varying:
        detail = "; ".join(f"{d}: {_codes(df[d])}" for d in varying)
        raise ValueError(
            f"several series per country and period ({detail}); "
            "select one with `dimensions` in the theme file"
        )


def _codes(values: pd.Series, limit: int = 10) -> str:
    """The distinct codes in ``values``, sorted, listing at most ``limit``."""
    codes = sorted(values.astype(object).fillna("(missing)").astype(str).unique())
    more = f", ... ({len(codes)} in all)" if len(codes) > limit else ""
    return ", ".join(codes[:limit]) + more


def _period_to_year(period) -> float:
    """Reduce a TIME_PERIOD ('2019', '2019-01', '2019-01-01') to its year."""
    return pd.to_numeric(str(period)[:4], errors="coerce")


def normalize_observations(
    df: pd.DataFrame,
    short_name: str,
    dimensions: dict[str, str] | None = None,
    most_recent: bool = False,
) -> pd.DataFrame:
    """
    Turn raw Data360 rows into the tidy contract
    ``[indicator_short, country_code, year(int), value(float)]``.

    Steps: keep the series ``dimensions`` names, then the totals of the other
    disaggregation dimensions; cast TIME_PERIOD→year and OBS_VALUE→float and
    drop rows with no year/value; reject several series per country and period
    (``check_single_series``); with ``most_recent``, keep only each country-year's
    latest period (TIME_PERIOD compared as text, right for zero-padded periods
    such as ``2019-01-01``); then collapse duplicate ``(country_code, year)`` by
    mean (this folds other monthly series to an annual mean and averages rows
    that differ only in attributes, mirroring Excel AVERAGEIFS).
    """
    if df.empty:
        return pd.DataFrame(columns=TIDY_COLUMNS)

    df = filter_total_disaggregation(select_dimensions(df, dimensions or {}))
    out = pd.DataFrame({
        "indicator_short": short_name,
        "country_code": df["REF_AREA"].astype(str),
        "period": df["TIME_PERIOD"].astype(str),
        "year": df["TIME_PERIOD"].map(_period_to_year),
        "value": pd.to_numeric(df["OBS_VALUE"], errors="coerce"),
    })
    keep = out["year"].notna() & out["value"].notna()
    check_single_series(df[keep])
    out = out[keep].astype({"year": int})
    if out.empty:
        return pd.DataFrame(columns=TIDY_COLUMNS)
    if most_recent:
        latest = out.groupby(["country_code", "year"])["period"].transform("max")
        out = out[out["period"] == latest]
    out = out.groupby(
        ["indicator_short", "country_code", "year"], as_index=False
    )["value"].mean()
    return out[TIDY_COLUMNS]
