"""
compare_backends.py
===================
Check that the two Data360 backends give the same observations, before a
content is switched from ``legacy`` to ``portal`` (README → "Data360 backends")::

    python -m cpf_sync.compare_backends

Every indicator of the selection is fetched through both backends with the
pipeline's own ``fetch_all_observations``; the two results are compared per
indicator. Nothing is published. The exit code is 1 when any indicator differs.

Environment variables (as in ``pipeline``): ``CPF_SELECTION_DIR``,
``CPF_SELECTION_REF``, ``CPF_THEMES``, ``CPF_MAX_INDICATORS``,
``CPF_TIME_FROM``, ``CPF_TIME_TO``, ``CPF_FETCH_PROGRESS_LOG``. Each backend is
read at its own default endpoint; ``CPF_DATA360_URL`` and
``CPF_DATA360_BACKEND`` are not used.

Temporary: delete this module with the legacy backend.
"""
from __future__ import annotations

import os
import sys

import pandas as pd

from cpf_sync.indicator_yaml import parse_theme
from cpf_sync.pipeline import (
    build_session,
    fetch_all_observations,
    make_fetch_progress,
    resolve_indicator_limit,
    resolve_theme_filter,
    resolve_time_window,
    select_themes,
)
from cpf_sync.reference import load_country_reference
from cpf_sync.reference_client import fetch_reference_payloads
from cpf_sync.selection import DEFAULT_SELECTION_REF, load_selection, load_theme_doc

_KEYS = ["country_code", "year"]


def _values(data: pd.DataFrame, short_name: str) -> pd.DataFrame:
    """One indicator's ``[country_code, year, value]`` rows of a tidy frame."""
    rows = data.loc[data["indicator_short"] == short_name, [*_KEYS, "value"]]
    # A run with no data at all has untyped columns, which would not merge.
    return rows.astype({"country_code": str, "year": "int64", "value": "float64"})


def compare_runs(legacy: tuple[pd.DataFrame, list[dict]],
                 portal: tuple[pd.DataFrame, list[dict]]) -> list[dict]:
    """
    Compare two ``fetch_all_observations`` results for the same fetch specs.

    Returns one row per indicator, in list order: each backend's status, row
    count and error; the country-years only in legacy and only in portal; the
    country-years whose value differs (compared exactly) and the largest gap.
    ``same`` is true when the statuses and errors are equal and no row differs.
    """
    (legacy_data, legacy_report), (portal_data, portal_report) = legacy, portal
    rows: list[dict] = []
    for old, new in zip(legacy_report, portal_report, strict=True):
        merged = _values(legacy_data, old["short_name"]).merge(
            _values(portal_data, new["short_name"]),
            on=_KEYS, how="outer", suffixes=("_legacy", "_portal"), indicator=True,
        )
        matched = merged[merged["_merge"] == "both"]
        gap = (matched["value_legacy"] - matched["value_portal"]).abs()
        row = {
            "short_name": old["short_name"],
            "dataset_id": old["dataset_id"],
            "indicator_id": old["indicator_id"],
            "legacy_status": old["status"],
            "portal_status": new["status"],
            "legacy_rows": old["n_rows"],
            "portal_rows": new["n_rows"],
            "only_legacy": int((merged["_merge"] == "left_only").sum()),
            "only_portal": int((merged["_merge"] == "right_only").sum()),
            "value_diffs": int((gap > 0).sum()),
            "max_abs_diff": float(gap.max()) if len(gap) else 0.0,
            "legacy_error": old.get("error"),
            "portal_error": new.get("error"),
        }
        row["same"] = (
            row["legacy_status"] == row["portal_status"]
            and row["legacy_error"] == row["portal_error"]
            and not (row["only_legacy"] or row["only_portal"] or row["value_diffs"])
        )
        rows.append(row)
    return rows


def format_row(row: dict) -> str:
    """One report line for an indicator: ``same``, or ``DIFFERENT`` with what differs."""
    if row["same"]:
        return f"{row['short_name']}: same ({row['legacy_status']}, {row['legacy_rows']} rows)"
    parts = [
        f"legacy {row['legacy_status']} ({row['legacy_rows']} rows)",
        f"portal {row['portal_status']} ({row['portal_rows']} rows)",
        f"{row['only_legacy']} country-years only in legacy",
        f"{row['only_portal']} only in portal",
        f"{row['value_diffs']} values differ (largest gap {row['max_abs_diff']:g})",
    ]
    for backend in ("legacy", "portal"):
        if row[f"{backend}_error"]:
            parts.append(f"{backend} error: {row[f'{backend}_error']}")
    return f"{row['short_name']}: DIFFERENT - " + ", ".join(parts)


def main() -> int:
    """Compare both backends over every selected theme; 1 when any indicator differs."""
    session = build_session()
    limit = resolve_indicator_limit(os.getenv("CPF_MAX_INDICATORS"))
    time_from, time_to = resolve_time_window(os.getenv("CPF_TIME_FROM"),
                                             os.getenv("CPF_TIME_TO"))
    print(f"[compare] years: {time_from} to {time_to}", flush=True)
    selection = load_selection(os.getenv("CPF_SELECTION_DIR") or None, session=session,
                               ref=os.getenv("CPF_SELECTION_REF") or DEFAULT_SELECTION_REF)
    entries = select_themes(selection.themes, resolve_theme_filter(os.getenv("CPF_THEMES")))
    ref = load_country_reference(fetch_reference_payloads(session=session))
    country_codes = set(ref["country_code"].dropna())
    progress = make_fetch_progress(os.getenv("CPF_FETCH_PROGRESS_LOG"))

    n_indicators = n_different = 0
    for entry in entries:
        sel = parse_theme(load_theme_doc(selection, entry), entry["id"], selection.theme_schema)
        runs = {}
        for backend in ("legacy", "portal"):
            print(f"[compare] theme {entry['id']}: fetching from the {backend} backend ...",
                  flush=True)
            runs[backend] = fetch_all_observations(
                sel.fetch_specs, country_codes, session=session, time_from=time_from,
                time_to=time_to, limit=limit, on_progress=progress, backend=backend,
            )
        for row in compare_runs(runs["legacy"], runs["portal"]):
            print(f"[compare] {entry['id']} {format_row(row)}", flush=True)
            n_indicators += 1
            n_different += not row["same"]

    print(f"[compare] {n_different} of {n_indicators} indicators differ "
          "between the legacy and portal backends")
    return 1 if n_different else 0


if __name__ == "__main__":
    sys.exit(main())
