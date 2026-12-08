"""
pipeline.py
===========
Refresh pipeline: for every theme in the indicator selection, pull its
indicator observations from Data360 and publish them as pins, then publish the
shared FMR country reference and, last, the themes index cpf-api reads at
startup.

Each theme is isolated: a theme whose file fails validation, or one of whose
sectors ends up with no indicator data, is not published — its previous pins
and index entry stay as they were — and the run fails at the end, after the
healthy themes are published.

The scheduled entry point is the Quarto document (``cpf-data360-sync.qmd``),
which calls these functions stage-by-stage and renders a report. ``main()`` is
retained as a plain-CLI fallback::

    python -m cpf_sync.pipeline                       # publish to the local pins board
    CPF_PINS_BOARD=connect python -m cpf_sync.pipeline   # publish to Posit Connect

Environment variables:
  * ``CPF_SELECTION_DIR``   – local cpf-indicator-selection checkout (else the
                              raw files on branch ``CPF_SELECTION_REF``)
  * ``CPF_SELECTION_REF``   – selection branch to read (default ``main``; ``DEV``
                              for the DEV chain); ignored with ``CPF_SELECTION_DIR``
  * ``CPF_THEMES``          – comma-separated theme ids to refresh (default all);
                              skipped themes keep their previous index entries
  * ``CPF_TIME_FROM``       – first year to publish (default 2000)
  * ``CPF_TIME_TO``         – last year to publish (default: the year of the
                              refresh, so forecasts for later years are left
                              out). Both are four-digit years
  * ``CPF_DATA360_BACKEND`` – the Data360 API to fetch from: ``legacy`` (default,
                              ``data360_client``) or ``portal``
                              (``data360_portal_client``)
  * ``CPF_DATA360_URL``     – full data endpoint URL of the selected backend,
                              used as given (default: that backend's endpoint,
                              ``BACKEND_URLS``); must serve that backend's API
  * ``CPF_MAX_INDICATORS``  – cap each theme to its first N indicators for local
                              testing (unset/<=0 = all). A set value publishes a
                              PARTIAL pin set — see the qmd report warning.
  * ``CPF_ALLOW_PARTIAL_PUBLISH=1`` – required to publish a ``CPF_THEMES`` or
                              ``CPF_MAX_INDICATORS`` run to the ``connect`` board.
  * ``CPF_FETCH_PROGRESS_LOG`` – optional file path; also append per-indicator
                              fetch progress here so a ``tail -f`` can watch a
                              full render live (local testing convenience).
  * pins board vars – see ``pin_store``.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pandas as pd

from cpf_sync.data360_client import (
    DATA_URL,
    _codes,
    _period_to_year,
    fetch_indicator_observations,
    filter_total_disaggregation,
    normalize_observations,
    select_dimensions,
)
from cpf_sync.data360_portal_client import PORTAL_DATA_URL, fetch_portal_observations
from cpf_sync.indicator_yaml import IndicatorSelection, parse_theme
from cpf_sync.pin_store import (
    get_board,
    read_index,
    write_index,
    write_reference,
    write_theme,
)
from cpf_sync.reference import _attach_classification_codes, load_country_reference
from cpf_sync.reference_client import fetch_reference_payloads
from cpf_sync.selection import (
    DEFAULT_SELECTION_REF,
    Selection,
    load_selection,
    load_theme_doc,
)

# Contract column order expected by the analysis pipeline (== old load_raw_data).
RAW_COLUMNS = [
    "sector", "indicator", "indicator_short",
    "country_code", "country", "year", "value",
]
DEFAULT_TIME_FROM = 2000
INDEX_SCHEMA_VERSION = 1

# The Data360 APIs the observations can be fetched from (``CPF_DATA360_BACKEND``),
# each with its default data endpoint. ``legacy`` is about to be deprecated;
# README → "Data360 backends" describes the switch to ``portal``.
DEFAULT_BACKEND = "legacy"
BACKEND_URLS = {"legacy": DATA_URL, "portal": PORTAL_DATA_URL}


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


@dataclass
class ThemeResult:
    """What ``run_theme`` did for one theme; ``ok=False`` keeps its previous index entry."""

    theme_id: str
    theme_name: str
    ok: bool
    error: str | None = None
    sel: IndicatorSelection | None = None
    report: list[dict] = field(default_factory=list)
    metadata: dict | None = None
    n_rows: int = 0
    observations_pin: str | None = None
    metadata_pin: str | None = None
    generated_at: str | None = None


def resolve_theme_filter(raw: str | None) -> list[str] | None:
    """Parse ``CPF_THEMES`` (comma-separated ids); unset/blank means every theme."""
    ids = [part.strip() for part in (raw or "").split(",") if part.strip()]
    return ids or None


def select_themes(themes: list[dict], only: list[str] | None) -> list[dict]:
    """The index entries to refresh, in index order. Unknown ids in ``only`` raise."""
    if only is None:
        return themes
    unknown = [t for t in only if t not in {e["id"] for e in themes}]
    if unknown:
        raise ValueError(f"unknown theme id(s) in CPF_THEMES: {unknown}")
    return [e for e in themes if e["id"] in only]


def check_partial_publish(board_target: str, limit: int | None,
                          only: list[str] | None, allow: str | None) -> None:
    """Refuse a limited run (``CPF_MAX_INDICATORS`` / ``CPF_THEMES``) on ``connect``."""
    if board_target == "connect" and (limit or only) and allow != "1":
        raise RuntimeError(
            "Refusing to publish a PARTIAL run to the 'connect' board: "
            "CPF_MAX_INDICATORS or CPF_THEMES is set with CPF_PINS_BOARD=connect. "
            "Set CPF_ALLOW_PARTIAL_PUBLISH=1 to override."
        )


def resolve_data360_backend(raw: str | None) -> str:
    """
    Parse ``CPF_DATA360_BACKEND``, ignoring case and surrounding spaces.
    Unset/blank means ``DEFAULT_BACKEND``. A name that is not a ``BACKEND_URLS``
    key raises ``ValueError`` before any fetch.
    """
    name = (raw or "").strip().lower() or DEFAULT_BACKEND
    if name not in BACKEND_URLS:
        raise ValueError(
            f"CPF_DATA360_BACKEND must be one of {sorted(BACKEND_URLS)}, got {name!r}"
        )
    return name


def resolve_data360_url(raw: str | None, backend: str = DEFAULT_BACKEND) -> str:
    """
    Parse ``CPF_DATA360_URL``, the full Data360 data endpoint URL of ``backend``.
    Unset/blank means that backend's endpoint (``BACKEND_URLS``). Anything not
    ``http(s)://`` raises ``ValueError`` before any fetch: the per-indicator
    isolation would otherwise hide a bad URL behind every theme failing for
    lack of data.
    """
    url = (raw or "").strip()
    if not url:
        return BACKEND_URLS[backend]
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"CPF_DATA360_URL must be an http(s):// URL, got {url!r}")
    return url


def refresh_year() -> int:
    """The year of the refresh: the current year, in UTC."""
    return datetime.now(timezone.utc).year


def _year(raw: str | None, variable: str) -> int | None:
    """A four-digit year from an ENV value; ``None`` when unset/blank."""
    text = (raw or "").strip()
    if not text:
        return None
    if not re.fullmatch(r"\d{4}", text):
        raise ValueError(f"{variable} must be a four-digit year, got {text!r}")
    return int(text)


def resolve_time_window(raw_from: str | None, raw_to: str | None) -> tuple[int, int]:
    """
    Parse ``CPF_TIME_FROM`` and ``CPF_TIME_TO`` into the first and last year to
    publish, both included. Unset/blank means ``DEFAULT_TIME_FROM`` and
    ``refresh_year()``. Anything but a four-digit year, or a start after the
    end, raises ``ValueError`` before any fetch.

    Years only: both Data360 APIs compare a full date as text, which drops
    periods (an end of ``2023-12-31`` loses every quarter of 2023).
    """
    time_from = _year(raw_from, "CPF_TIME_FROM")
    time_to = _year(raw_to, "CPF_TIME_TO")
    time_from = DEFAULT_TIME_FROM if time_from is None else time_from
    time_to = refresh_year() if time_to is None else time_to
    if time_from > time_to:
        raise ValueError(f"CPF_TIME_FROM ({time_from}) is after the end year ({time_to})")
    return time_from, time_to


def _backend_fetch(backend: str) -> Callable[..., pd.DataFrame]:
    """
    The fetch function of ``backend``; an unknown name raises ``KeyError``. Both
    functions take the same arguments and return the same raw observation rows.
    They are read from the module at call time, so a test can replace either one.
    """
    return {
        "legacy": fetch_indicator_observations,
        "portal": fetch_portal_observations,
    }[backend]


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


def several_rows_warning(raw: pd.DataFrame, dimensions: dict[str, str]) -> str:
    """
    What ``normalize_observations`` averaged without being asked to: ``""`` when
    each country and period has one row left after the theme file's
    ``dimensions`` and the total filter, else how many country-periods have
    several, the most rows in one, and every column those rows differ in, with
    its codes.

    ``normalize_observations`` refuses several series only in its
    ``SERIES_DIMENSIONS``; rows that differ in any other column (a revenue
    category, a sector) are averaged. Several periods of one year (months,
    quarters) are not several rows of a period.
    """
    df = filter_total_disaggregation(select_dimensions(raw, dimensions))
    has_year = df["TIME_PERIOD"].map(_period_to_year).notna()
    has_value = pd.to_numeric(df["OBS_VALUE"], errors="coerce").notna()
    df = df[has_year & has_value]                 # the rows normalize_observations keeps
    period = ["REF_AREA", "TIME_PERIOD"]
    n_rows = df.groupby(period).size()
    several = n_rows[n_rows > 1]
    if several.empty:
        return ""
    found = (f"{len(several)} of {len(n_rows)} country-periods average several rows "
             f"(up to {several.max()}): ")
    repeated = df[df.duplicated(period, keep=False)]
    columns = [c for c in repeated.columns if c not in (*period, "OBS_VALUE")]
    differing = []
    if columns:
        n_codes = repeated.groupby(period)[columns].nunique(dropna=False).max()
        differing = [c for c in columns if n_codes[c] > 1]
    if not differing:
        return found + "no column tells the rows apart"
    return (found + "; ".join(f"{c}: {_codes(repeated[c])}" for c in differing)
            + "; select one series with `dimensions` in the theme file")


def fetch_all_observations(
    fetch_specs: list[dict],
    country_codes: set[str],
    session=None,
    time_from: int = DEFAULT_TIME_FROM,
    limit: int | None = None,
    on_progress: Callable[[dict], None] | None = None,
    data_url: str | None = None,
    backend: str = DEFAULT_BACKEND,
    time_to: int | None = None,
) -> tuple[pd.DataFrame, list[dict]]:
    """
    Fetch + normalise every indicator, filtered to reference countries.

    Returns the concatenated tidy frame
    ``[indicator_short, country_code, year, value]`` and a per-indicator
    ``fetch_report``. Per-indicator failures are isolated and reported. Each
    report row records the query next to its outcome: ``dataset_id`` and
    ``indicator_id`` as sent to Data360, and ``dimensions``, the theme file's
    series filter on the downloaded rows, as ``"DIM=code; DIM=code"`` text.

    Only the years ``time_from`` to ``time_to``, both included, are published;
    ``time_to=None`` means ``refresh_year()``. Both years are sent to Data360,
    which ignores a start year sent alone, and years outside them are dropped
    here too, because the APIs also ignore a year they cannot read.

    ``limit`` (if set) caps the run to the first N ``fetch_specs`` — a local
    testing knob (see ``CPF_MAX_INDICATORS``). ``on_progress`` (if set) is called
    once per indicator with an event dict ``{i, n, short_name, status, n_rows}``
    (``n`` is the post-limit count); see ``make_fetch_progress``. ``backend``
    is the Data360 API to fetch from (see ``CPF_DATA360_BACKEND``) and
    ``data_url`` its data endpoint (see ``CPF_DATA360_URL``; ``None`` means the
    backend's own).
    """
    specs = fetch_specs if limit is None else fetch_specs[:limit]
    n = len(specs)
    fetch = _backend_fetch(backend)
    data_url = data_url or BACKEND_URLS[backend]
    time_to = refresh_year() if time_to is None else time_to
    frames: list[pd.DataFrame] = []
    report: list[dict] = []

    for i, spec in enumerate(specs, start=1):
        short = spec["short_name"]
        dimensions = spec.get("dimensions") or {}
        # The report records the query as used: e.g. "UNIT_MEASURE=PT_GDP; SEX=_T"
        # (theme-file order) for the dimensions, "" when none is set.
        query = {
            "dataset_id": spec["dataset_id"],
            "indicator_id": spec["indicator_id"],
            "dimensions": "; ".join(f"{dim}={code}" for dim, code in dimensions.items()),
        }
        try:
            raw = fetch(
                query["dataset_id"], query["indicator_id"],
                time_from=time_from, time_to=time_to, session=session, base_url=data_url,
            )
            if not raw.empty:
                # Before normalising, so aggregates (WLD, regions) neither drive
                # the total filter nor trip the several-series check.
                raw = raw[raw["REF_AREA"].isin(country_codes)]
            tidy = normalize_observations(
                raw, short,
                dimensions=dimensions,
                most_recent=spec.get("most_recent", False),
            )
            tidy = tidy[tidy["year"].between(time_from, time_to)]
            warning = several_rows_warning(raw, dimensions) if len(tidy) else ""
        except Exception as exc:  # isolate one bad indicator from the whole run
            report.append({
                "short_name": short, **query, "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "n_rows": 0, "n_countries": 0,
            })
            if on_progress is not None:
                on_progress({"i": i, "n": n, "short_name": short,
                             "status": "error", "n_rows": 0})
            continue

        n_rows = int(len(tidy))
        status = "ok" if n_rows else "empty"
        report.append({
            "short_name": short,
            **query,
            "status": status,
            "n_rows": n_rows,
            "n_countries": int(tidy["country_code"].nunique()),
            # Present only when rows were averaged, as `error` is only on an error.
            **({"warning": warning} if warning else {}),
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


def build_snapshot_payload(sel, data: pd.DataFrame, report: list[dict], theme: str,
                           n_ref_countries: int, generated_at: str) -> dict:
    """Assemble the metadata pin payload; selection/records limited to indicators with data."""
    present = set(data["indicator_short"].unique())
    active = [s for s in sel.selection if s in present]
    return {
        "indicator_metadata": sel.metadata,
        "selection": active,
        "records": [r for r in sel.records if r["short_name"] in present],
        "generated_at": generated_at,
        "theme": theme,
        "n_countries_reference": n_ref_countries,
        "fetch_report": report,
    }


def sectors_without_data(sel, data: pd.DataFrame, report: list[dict]) -> list[str]:
    """
    Sectors, in list order, that had at least one indicator fetched but none
    with data. Sectors a ``CPF_MAX_INDICATORS`` cap left unfetched are not counted.
    """
    attempted = {r["short_name"] for r in report}
    present = set(data["indicator_short"].unique())
    sectors: dict[str, bool] = {}
    for short in sel.selection:
        if short in attempted:
            sector = sel.metadata[short]["sector"]
            sectors[sector] = sectors.get(sector, False) or short in present
    return [sector for sector, has_data in sectors.items() if not has_data]


def fetch_errors_note(sel, report: list[dict], sectors: list[str]) -> str:
    """
    For the theme error on empty ``sectors``: how many of their fetched
    indicators failed to fetch, and the first error; ``""`` when none failed.
    Without it, an endpoint that fails every request (a wrong
    ``CPF_DATA360_URL``) reads like a theme with no data.
    """
    fetched = [r for r in report
               if sel.metadata.get(r["short_name"], {}).get("sector") in sectors]
    errors = [r["error"] for r in fetched if r["status"] == "error"]
    if not errors:
        return ""
    return (f"; {len(errors)} of their {len(fetched)} indicators failed to fetch, "
            f"first: {errors[0]}")


def run_theme(entry: dict, selection: Selection, ref: pd.DataFrame, board, *,
              session=None, time_from: int = DEFAULT_TIME_FROM, limit: int | None = None,
              on_progress: Callable[[dict], None] | None = None,
              generated_at: str | None = None, data_url: str | None = None,
              backend: str = DEFAULT_BACKEND, time_to: int | None = None) -> ThemeResult:
    """
    Validate, fetch and publish one theme (``entry`` is its ``themes.yaml`` row).

    Never raises for a problem with the theme itself: a validation error, an
    unreadable file, a sector with no data or a failed write is returned as
    ``ok=False``, and the index keeps the theme's previous entry. Only a failed
    write can have published anything: the two pin writes are not atomic, so
    the observations pin may already hold this run's data (``write_theme``).
    """
    result = ThemeResult(theme_id=entry["id"], theme_name=entry["name"], ok=False)
    try:
        result.sel = parse_theme(load_theme_doc(selection, entry), entry["id"],
                                 selection.theme_schema)
        country_codes = set(ref["country_code"].dropna())
        data, result.report = fetch_all_observations(
            result.sel.fetch_specs, country_codes, session=session, time_from=time_from,
            time_to=time_to, limit=limit, on_progress=on_progress, data_url=data_url,
            backend=backend,
        )
        data = assemble_data(data, ref, result.sel.metadata)
        empty = sectors_without_data(result.sel, data, result.report)
        if empty:
            raise ValueError(f"no indicator data for sector(s): {empty}"
                             + fetch_errors_note(result.sel, result.report, empty))

        result.generated_at = generated_at or datetime.now(timezone.utc).isoformat()
        result.metadata = build_snapshot_payload(
            result.sel, data, result.report, entry["id"], len(country_codes),
            result.generated_at,
        )
        result.observations_pin, result.metadata_pin = write_theme(
            board, entry["id"], data, result.metadata,
        )
        result.n_rows = int(len(data))
        result.ok = True
    except Exception as exc:  # isolate one bad theme from the others
        result.error = f"{type(exc).__name__}: {exc}"
    return result


def build_index(previous: dict | None, themes: list[dict], results: list[ThemeResult],
                reference_name: str, generated_at: str) -> dict:
    """
    The themes index pin payload.

    One entry per theme listed in ``themes`` (``themes.yaml`` order, ``order``
    1-based): this run's pin names for a theme it published, else the theme's
    entry from the ``previous`` index (failed or skipped this run). A listed
    theme with neither is left out; a theme no longer listed is dropped.
    """
    previous_entries = {t["theme_id"]: t for t in (previous or {}).get("themes", [])}
    published = {r.theme_id: r for r in results if r.ok}
    entries = []
    for order, theme in enumerate(themes, start=1):
        if theme["id"] in published:
            r = published[theme["id"]]
            entry = {
                "theme_id": theme["id"], "theme_name": theme["name"], "order": order,
                "observations_pin": r.observations_pin, "metadata_pin": r.metadata_pin,
                "generated_at": r.generated_at,
            }
        elif theme["id"] in previous_entries:
            entry = {**previous_entries[theme["id"]], "order": order}
        else:
            continue
        entries.append(entry)
    return {
        "schema_version": INDEX_SCHEMA_VERSION,
        "generated_at": generated_at,
        "reference_pin": reference_name,
        "themes": entries,
    }


def raise_for_failed_themes(results: list[ThemeResult]) -> None:
    """Raise ``RuntimeError`` listing every theme this run did not publish."""
    failed = [r for r in results if not r.ok]
    if failed:
        raise RuntimeError(
            "Theme(s) not published; their previous pins and index entries are kept: "
            + "; ".join(f"{r.theme_id}: {r.error}" for r in failed)
        )


def main() -> list[ThemeResult]:
    """Refresh every selected theme, then the reference, then the index (last)."""
    session = build_session()
    board_target = os.getenv("CPF_PINS_BOARD", "folder")
    limit = resolve_indicator_limit(os.getenv("CPF_MAX_INDICATORS"))
    only = resolve_theme_filter(os.getenv("CPF_THEMES"))
    check_partial_publish(board_target, limit, only, os.getenv("CPF_ALLOW_PARTIAL_PUBLISH"))
    backend = resolve_data360_backend(os.getenv("CPF_DATA360_BACKEND"))
    data_url = resolve_data360_url(os.getenv("CPF_DATA360_URL"), backend)
    time_from, time_to = resolve_time_window(os.getenv("CPF_TIME_FROM"),
                                             os.getenv("CPF_TIME_TO"))
    print(f"[refresh] Data360 backend: {backend}, endpoint: {data_url}")
    print(f"[refresh] years: {time_from} to {time_to}")
    if limit is not None:
        print(f"[refresh] LIMIT ACTIVE - first {limit} indicators per theme "
              f"(CPF_MAX_INDICATORS); pins will be PARTIAL")

    print("[refresh] loading the indicator selection ...")
    selection = load_selection(os.getenv("CPF_SELECTION_DIR") or None, session=session,
                               ref=os.getenv("CPF_SELECTION_REF") or DEFAULT_SELECTION_REF)
    entries = select_themes(selection.themes, only)
    print(f"[refresh] themes: {[e['id'] for e in entries]}")

    print("[refresh] fetching FMR country reference ...")
    ref = load_country_reference(fetch_reference_payloads(session=session))
    print(f"[refresh] {ref['country_code'].nunique()} reference countries")

    board = get_board()
    progress = make_fetch_progress(os.getenv("CPF_FETCH_PROGRESS_LOG"))
    results = []
    for entry in entries:
        print(f"[refresh] theme {entry['id']}: fetching Data360 observations ...")
        result = run_theme(entry, selection, ref, board, session=session,
                           time_from=time_from, time_to=time_to, limit=limit,
                           on_progress=progress, data_url=data_url, backend=backend)
        if result.ok:
            print(f"[refresh] theme {entry['id']}: published {result.observations_pin}, "
                  f"{result.metadata_pin} ({result.n_rows} rows, "
                  f"{len(result.metadata['selection'])} active indicators)")
        else:
            print(f"[refresh] theme {entry['id']}: NOT published - {result.error}")
        for row in result.report:
            if row.get("warning"):
                print(f"[refresh] theme {entry['id']}: WARNING {row['short_name']}: "
                      f"{row['warning']}")
        results.append(result)

    reference_name = write_reference(board, ref)
    index = build_index(read_index(board), selection.themes, results, reference_name,
                        datetime.now(timezone.utc).isoformat())
    index_name = write_index(board, index)
    print(f"[refresh] published {reference_name} and {index_name}: "
          f"{[t['theme_id'] for t in index['themes']]}")
    raise_for_failed_themes(results)
    return results


if __name__ == "__main__":
    main()
