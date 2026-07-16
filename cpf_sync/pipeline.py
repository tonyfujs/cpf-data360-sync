"""
pipeline.py
===========
Refresh pipeline: pull indicator observations from Data360 and the country
reference from the FMR API, then publish them as pins for cpf-api to read at
startup.

This is cpf-api ``src/refresh.py`` with its imports rewired to ``cpf_sync.*``.
The scheduled entry point is the Quarto document (``cpf-data360-sync.qmd``),
which calls these functions stage-by-stage and renders a report. ``main()`` is
retained as a plain-CLI fallback::

    python -m cpf_sync.pipeline                       # publish to the local pins board
    CPF_PINS_BOARD=connect python -m cpf_sync.pipeline   # publish to Posit Connect

Environment variables:
  * ``CPF_INDICATOR_YAML``  – local enriched YAML path (else fetch from GitHub)
  * ``CPF_PILLAR``          – pillar to load (default ``planet``)
  * ``CPF_TIME_FROM``       – earliest year to fetch (default 2000)
  * pins board vars – see ``pin_store``.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pandas as pd

from cpf_sync.data360_client import fetch_indicator_observations, normalize_observations
from cpf_sync.indicator_yaml import (
    fetch_enriched_yaml_from_github,
    load_enriched_yaml,
    parse_indicator_selection,
)
from cpf_sync.pin_store import get_board, write_snapshot
from cpf_sync.reference import _attach_classification_codes, load_country_reference
from cpf_sync.reference_client import fetch_reference_payloads

# Contract column order expected by the analysis pipeline (== old load_raw_data).
RAW_COLUMNS = [
    "sector", "indicator", "indicator_short",
    "country_code", "country", "year", "value",
]
DEFAULT_TIME_FROM = int(os.getenv("CPF_TIME_FROM", "2000"))


def build_session():
    """A requests.Session with retry/backoff for the batch pulls."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    retry = Retry(
        total=4,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=frozenset({"GET", "POST"}),
    )
    sess = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess


def load_indicator_document(session=None) -> dict:
    """Load the enriched YAML from a local path (CPF_INDICATOR_YAML) or GitHub."""
    local = os.getenv("CPF_INDICATOR_YAML")
    if local:
        return load_enriched_yaml(local)
    return fetch_enriched_yaml_from_github(session=session)


def fetch_all_observations(
    fetch_specs: list[dict],
    country_codes: set[str],
    session=None,
    time_from: int = DEFAULT_TIME_FROM,
) -> tuple[pd.DataFrame, list[dict]]:
    """
    Fetch + normalise every indicator, filtered to reference countries.

    Returns the concatenated tidy frame
    ``[indicator_short, country_code, year, value]`` and a per-indicator
    ``fetch_report``. Per-indicator failures are isolated and reported.
    """
    frames: list[pd.DataFrame] = []
    report: list[dict] = []

    for spec in fetch_specs:
        short = spec["short_name"]
        try:
            raw = fetch_indicator_observations(
                spec["dataset_id"], spec["indicator_id"],
                time_from=time_from, session=session,
            )
            tidy = normalize_observations(raw, short)
        except Exception as exc:  # isolate one bad indicator from the whole run
            report.append({
                "short_name": short, "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "n_rows": 0, "n_countries": 0,
            })
            continue

        tidy = tidy[tidy["country_code"].isin(country_codes)]
        n_rows = int(len(tidy))
        report.append({
            "short_name": short,
            "status": "ok" if n_rows else "empty",
            "n_rows": n_rows,
            "n_countries": int(tidy["country_code"].nunique()),
        })
        if n_rows:
            frames.append(tidy)

    if frames:
        data = pd.concat(frames, ignore_index=True)
    else:
        data = pd.DataFrame(columns=["indicator_short", "country_code", "year", "value"])
    return data, report


def assemble_data(data: pd.DataFrame, ref: pd.DataFrame, metadata: dict) -> pd.DataFrame:
    """
    Fill the legacy passthrough columns (sector / indicator / country) and attach
    region_code + income_group_code, producing the load_raw_data contract.
    """
    meta_df = pd.DataFrame(
        [
            {"indicator_short": k, "sector": v["sector"], "indicator": v["full_name"]}
            for k, v in metadata.items()
        ],
        columns=["indicator_short", "sector", "indicator"],
    )
    names = ref[["country_code", "country_name"]].rename(columns={"country_name": "country"})
    out = (
        data
        .merge(meta_df, on="indicator_short", how="left")
        .merge(names, on="country_code", how="left")
    )
    out = out[RAW_COLUMNS]
    return _attach_classification_codes(out, ref)


def build_snapshot_payload(sel, data: pd.DataFrame, report: list[dict], pillar: str,
                           n_ref_countries: int, generated_at: str) -> dict:
    """Assemble the metadata pin payload; selection/records limited to indicators with data."""
    present = set(data["indicator_short"].unique())
    active = [s for s in sel.selection if s in present]
    return {
        "indicator_metadata": sel.metadata,
        "selection": active,
        "records": [r for r in sel.records if r["short_name"] in present],
        "generated_at": generated_at,
        "pillar": pillar,
        "n_countries_reference": n_ref_countries,
        "fetch_report": report,
    }


def main() -> dict:
    """Run the full refresh and publish the three pins. Returns the metadata payload."""
    pillar = os.getenv("CPF_PILLAR", "planet")
    session = build_session()

    print(f"[refresh] loading enriched YAML (pillar={pillar}) ...")
    doc = load_indicator_document(session)
    sel = parse_indicator_selection(doc, pillar=pillar)
    print(f"[refresh] {len(sel.selection)} indicators selected")

    print("[refresh] fetching FMR country reference ...")
    ref = load_country_reference(fetch_reference_payloads(session=session))
    country_codes = set(ref["country_code"].dropna())
    print(f"[refresh] {len(country_codes)} reference countries")

    print("[refresh] fetching Data360 observations ...")
    data, report = fetch_all_observations(sel.fetch_specs, country_codes, session=session)
    data = assemble_data(data, ref, sel.metadata)

    metadata = build_snapshot_payload(
        sel, data, report, pillar, len(country_codes),
        datetime.now(timezone.utc).isoformat(),
    )

    board = get_board()
    write_snapshot(board, data, ref, metadata)

    ok = sum(1 for r in report if r["status"] == "ok")
    empty = [r["short_name"] for r in report if r["status"] != "ok"]
    print(f"[refresh] published pins: {len(data)} observation rows, "
          f"{len(metadata['selection'])} active indicators ({ok} ok).")
    if empty:
        print(f"[refresh] WARNING — no data for: {empty}")
    return metadata


if __name__ == "__main__":
    main()
