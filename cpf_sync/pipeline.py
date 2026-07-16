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
  * ``CPF_MAX_INDICATORS``  – cap the run to the first N indicators for local
                              testing (unset/<=0 = all). A set value publishes a
                              PARTIAL pin set — see the qmd report warning.
  * ``CPF_FETCH_PROGRESS_LOG`` – optional file path; also append per-indicator
                              fetch progress here so a ``tail -f`` can watch a
                              full render live (local testing convenience).
  * pins board vars – see ``pin_store``.
"""
from __future__ import annotations

import os
import sys
from collections.abc import Callable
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


def resolve_indicator_limit(raw: str | None) -> int | None:
    """
    Parse ``CPF_MAX_INDICATORS``. A positive int caps the run to the first N
    indicators; unset/blank/non-numeric/<=0 all mean "no limit" (full refresh).
    """
    if raw is None or str(raw).strip() == "":
        return None
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def make_fetch_progress(log_path: str | None = None) -> Callable[[dict], None]:
    """
    Build the per-indicator progress callback passed to ``fetch_all_observations``.

    Emits one clean line per indicator to stderr; if ``log_path`` is set, also
    appends the same line to that file (flushed) so a ``tail -f`` can watch a
    full ``quarto render`` live. The log is truncated at start so each run's file
    shows only that run. ASCII-only (``->``) to stay Windows cp1252-safe.
    """
    if log_path:
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write("")

    def _cb(event: dict) -> None:
        line = (f"[fetch] {event['i']}/{event['n']} {event['short_name']} "
                f"-> {event['status']} ({event['n_rows']} rows)")
        print(line, file=sys.stderr, flush=True)
        if log_path:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    return _cb


def fetch_all_observations(
    fetch_specs: list[dict],
    country_codes: set[str],
    session=None,
    time_from: int = DEFAULT_TIME_FROM,
    limit: int | None = None,
    on_progress: Callable[[dict], None] | None = None,
) -> tuple[pd.DataFrame, list[dict]]:
    """
    Fetch + normalise every indicator, filtered to reference countries.

    Returns the concatenated tidy frame
    ``[indicator_short, country_code, year, value]`` and a per-indicator
    ``fetch_report``. Per-indicator failures are isolated and reported.

    ``limit`` (if set) caps the run to the first N ``fetch_specs`` — a local
    testing knob (see ``CPF_MAX_INDICATORS``). ``on_progress`` (if set) is called
    once per indicator with an event dict ``{i, n, short_name, status, n_rows}``
    (``n`` is the post-limit count); see ``make_fetch_progress``.
    """
    specs = fetch_specs if limit is None else fetch_specs[:limit]
    n = len(specs)
    frames: list[pd.DataFrame] = []
    report: list[dict] = []

    for i, spec in enumerate(specs, start=1):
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
            if on_progress is not None:
                on_progress({"i": i, "n": n, "short_name": short,
                             "status": "error", "n_rows": 0})
            continue

        tidy = tidy[tidy["country_code"].isin(country_codes)]
        n_rows = int(len(tidy))
        status = "ok" if n_rows else "empty"
        report.append({
            "short_name": short,
            "status": status,
            "n_rows": n_rows,
            "n_countries": int(tidy["country_code"].nunique()),
        })
        if on_progress is not None:
            on_progress({"i": i, "n": n, "short_name": short,
                         "status": status, "n_rows": n_rows})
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

    limit = resolve_indicator_limit(os.getenv("CPF_MAX_INDICATORS"))
    board_target = os.getenv("CPF_PINS_BOARD", "folder")
    if limit is not None:
        print(f"[refresh] LIMIT ACTIVE - first {limit} of {len(sel.fetch_specs)} "
              f"indicators (CPF_MAX_INDICATORS); pins will be PARTIAL")
        if board_target == "connect" and os.getenv("CPF_ALLOW_PARTIAL_PUBLISH") != "1":
            raise RuntimeError(
                "Refusing to publish a PARTIAL indicator set to the 'connect' "
                "board (CPF_MAX_INDICATORS set with CPF_PINS_BOARD=connect), which "
                "would overwrite production pins with a subset. "
                "Set CPF_ALLOW_PARTIAL_PUBLISH=1 to override."
            )

    print("[refresh] fetching Data360 observations ...")
    data, report = fetch_all_observations(
        sel.fetch_specs, country_codes, session=session, limit=limit,
        on_progress=make_fetch_progress(os.getenv("CPF_FETCH_PROGRESS_LOG")),
    )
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
