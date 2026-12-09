"""Tests for cpf_sync/compare_backends.py (both Data360 fetches are faked; no network)."""

from pathlib import Path

import pandas as pd
import pytest

from cpf_sync import compare_backends, pipeline
from cpf_sync.compare_backends import compare_runs

SELECTION_DIR = Path(__file__).parent / "fixtures" / "selection"


def _data(*rows):
    """A tidy frame, as fetch_all_observations returns it."""
    return pd.DataFrame(rows, columns=["indicator_short", "country_code", "year", "value"])


def _report(short, status="ok", n_rows=0, error=None):
    """One fetch_report row, as fetch_all_observations returns it."""
    row = {"short_name": short, "dataset_id": "D", "indicator_id": short.upper(),
           "dimensions": "", "status": status, "n_rows": n_rows,
           "n_countries": 1 if n_rows else 0}
    if error is not None:
        row["error"] = error
    return row


# ── compare_runs ────────────────────────────────────────────────────────────

def test_identical_runs_are_the_same():
    legacy = (_data(("a", "PER", 2020, 1.5), ("a", "PER", 2021, 2.5), ("b", "PER", 2020, 7.0)),
              [_report("a", n_rows=2), _report("b", n_rows=1)])
    portal = (_data(("a", "PER", 2020, 1.5), ("a", "PER", 2021, 2.5), ("b", "PER", 2020, 7.0)),
              [_report("a", n_rows=2), _report("b", n_rows=1)])
    rows = compare_runs(legacy, portal)
    assert [(r["short_name"], r["same"]) for r in rows] == [("a", True), ("b", True)]
    assert rows[0] == {
        "short_name": "a", "dataset_id": "D", "indicator_id": "A",
        "legacy_status": "ok", "portal_status": "ok", "legacy_rows": 2, "portal_rows": 2,
        "only_legacy": 0, "only_portal": 0, "value_diffs": 0, "max_abs_diff": 0.0,
        "legacy_error": None, "portal_error": None, "same": True,
    }


def test_rows_in_one_backend_only_are_counted_per_side():
    legacy = (_data(("a", "PER", 2020, 1.0), ("a", "PER", 2021, 2.0)), [_report("a", n_rows=2)])
    portal = (_data(("a", "PER", 2021, 2.0), ("a", "CHL", 2021, 3.0), ("a", "CHL", 2022, 4.0)),
              [_report("a", n_rows=3)])
    row = compare_runs(legacy, portal)[0]
    assert (row["only_legacy"], row["only_portal"], row["value_diffs"]) == (1, 2, 0)
    assert row["same"] is False


def test_a_changed_value_is_counted_with_its_size():
    legacy = (_data(("a", "PER", 2020, 1.5), ("a", "PER", 2021, 2.0)), [_report("a", n_rows=2)])
    portal = (_data(("a", "PER", 2020, 1.75), ("a", "PER", 2021, 2.0)), [_report("a", n_rows=2)])
    row = compare_runs(legacy, portal)[0]
    assert (row["only_legacy"], row["only_portal"], row["value_diffs"]) == (0, 0, 1)
    assert row["max_abs_diff"] == pytest.approx(0.25)
    assert row["same"] is False


def test_a_changed_status_differs_even_with_no_rows_to_compare():
    legacy = (_data(), [_report("a", status="error", error="ValueError: several series")])
    portal = (_data(), [_report("a", status="empty")])
    row = compare_runs(legacy, portal)[0]
    assert (row["legacy_status"], row["portal_status"]) == ("error", "empty")
    assert row["legacy_error"] == "ValueError: several series" and row["portal_error"] is None
    assert row["same"] is False


def test_a_backend_that_returned_no_data_at_all_is_compared():
    # fetch_all_observations then returns a frame with no rows and untyped columns.
    legacy = (_data(("a", "PER", 2020, 1.0)), [_report("a", n_rows=1)])
    portal = (_data(), [_report("a", status="empty")])
    row = compare_runs(legacy, portal)[0]
    assert (row["only_legacy"], row["only_portal"], row["same"]) == (1, 0, False)


def test_the_same_error_on_both_backends_is_the_same():
    error = "ValueError: several series per country and period (UNIT_MEASURE: A, B)"
    run = (_data(), [_report("a", status="error", error=error)])
    assert compare_runs(run, run)[0]["same"] is True


def test_different_errors_differ():
    legacy = (_data(), [_report("a", status="error", error="HTTPError: 500 Server Error")])
    portal = (_data(), [_report("a", status="error", error="HTTPError: 417 Client Error")])
    assert compare_runs(legacy, portal)[0]["same"] is False


def test_an_indicator_is_compared_with_its_own_rows_only():
    # b's missing row must not be charged to a.
    legacy = (_data(("a", "PER", 2020, 1.0), ("b", "PER", 2020, 5.0)),
              [_report("a", n_rows=1), _report("b", n_rows=1)])
    portal = (_data(("a", "PER", 2020, 1.0)),
              [_report("a", n_rows=1), _report("b", status="empty")])
    assert [(r["short_name"], r["same"], r["only_legacy"]) for r in compare_runs(legacy, portal)] == [
        ("a", True, 0), ("b", False, 1),
    ]


# ── main(): both backends over the fixture selection ────────────────────────

def _fetch(no_data=()):
    """A fetch stand-in for either backend: one PER row per indicator, except `no_data`."""
    def fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        if ind in no_data:
            return pd.DataFrame(columns=["REF_AREA", "TIME_PERIOD", "OBS_VALUE"])
        return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}])
    return fetch


@pytest.fixture
def compare_env(monkeypatch):
    """Env for main(): the fixture selection, a one-country reference, both fetches faked."""
    monkeypatch.setenv("CPF_SELECTION_DIR", str(SELECTION_DIR))
    for var in ("CPF_THEMES", "CPF_MAX_INDICATORS", "CPF_FETCH_PROGRESS_LOG",
                "CPF_TIME_FROM", "CPF_TIME_TO"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(compare_backends, "fetch_reference_payloads", lambda session=None: {})
    monkeypatch.setattr(compare_backends, "load_country_reference",
                        lambda payloads: pd.DataFrame([{"country_code": "PER"}]))
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _fetch())
    monkeypatch.setattr(pipeline, "fetch_portal_observations", _fetch())


def test_main_returns_0_when_both_backends_agree(compare_env, capsys):
    assert compare_backends.main() == 0
    out = capsys.readouterr().out
    assert "0 of 8 indicators differ" in out          # 5 planet + 3 infrastructure
    assert "DIFFERENT" not in out


def test_main_returns_1_and_names_the_indicator_that_differs(monkeypatch, compare_env, capsys):
    monkeypatch.setattr(pipeline, "fetch_portal_observations",
                        _fetch(no_data={"WB_WDI_EG_ELC_ACCS_ZS"}))
    assert compare_backends.main() == 1
    out = capsys.readouterr().out
    assert "1 of 8 indicators differ" in out
    different = [line for line in out.splitlines() if "DIFFERENT" in line]
    assert len(different) == 1
    assert "infrastructure access_to_electricity" in different[0]
    assert "legacy ok (1 rows)" in different[0] and "portal empty (0 rows)" in different[0]


def test_main_fetches_the_same_years_from_both_backends(monkeypatch, compare_env):
    windows = {"legacy": set(), "portal": set()}

    def recording(backend):
        def fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
            windows[backend].add((time_from, time_to))
            return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}])
        return fetch

    monkeypatch.setenv("CPF_TIME_FROM", "2010")
    monkeypatch.setenv("CPF_TIME_TO", "2021")
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", recording("legacy"))
    monkeypatch.setattr(pipeline, "fetch_portal_observations", recording("portal"))
    assert compare_backends.main() == 0
    assert windows == {"legacy": {(2010, 2021)}, "portal": {(2010, 2021)}}


def test_main_honours_cpf_themes_and_cpf_max_indicators(monkeypatch, compare_env, capsys):
    monkeypatch.setenv("CPF_THEMES", "planet")
    monkeypatch.setenv("CPF_MAX_INDICATORS", "2")
    assert compare_backends.main() == 0
    assert "0 of 2 indicators differ" in capsys.readouterr().out
