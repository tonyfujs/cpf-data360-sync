"""Tests for cpf_sync/pipeline.py orchestration helpers (Data360 fetch is mocked)."""

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pins
import pytest

from cpf_sync import pipeline
from cpf_sync.data360_client import DATA_URL
from cpf_sync.data360_portal_client import PORTAL_DATA_URL
from cpf_sync.indicator_yaml import IndicatorSelection
from cpf_sync.pipeline import (
    RAW_COLUMNS,
    ThemeResult,
    assemble_data,
    build_index,
    build_snapshot_payload,
    check_partial_publish,
    fetch_all_observations,
    make_fetch_progress,
    resolve_data360_backend,
    resolve_data360_url,
    resolve_indicator_limit,
    resolve_theme_filter,
    run_theme,
    select_themes,
)

SELECTION_DIR = Path(__file__).parent / "fixtures" / "selection"


def _specs(n):
    return [{"short_name": f"i{k}", "dataset_id": "D", "indicator_id": f"I{k}"}
            for k in range(n)]


def _ref():
    return pd.DataFrame([{
        "country_code": "PER", "country_name": "Peru",
        "region_code": "LCN", "region": "Latin America & Caribbean",
        "income_group_code": "UMC", "income_group": "Upper middle income",
    }])


def test_fetch_all_observations_filters_aggregates_and_reports(monkeypatch):
    def fake_fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        return pd.DataFrame([
            {"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"},
            {"REF_AREA": "WLD", "TIME_PERIOD": "2020", "OBS_VALUE": "9.0"},  # aggregate
        ])

    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_fetch)
    data, report = fetch_all_observations(
        [{"short_name": "a", "dataset_id": "D", "indicator_id": "I"}], country_codes={"PER"},
    )
    assert set(data["country_code"]) == {"PER"}          # WLD aggregate dropped
    assert report[0]["status"] == "ok"
    assert report[0]["n_rows"] == 1 and report[0]["n_countries"] == 1


def test_fetch_all_observations_isolates_errors(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(pipeline, "fetch_indicator_observations", boom)
    data, report = fetch_all_observations(
        [{"short_name": "a", "dataset_id": "D", "indicator_id": "I"}], country_codes={"PER"},
    )
    assert data.empty
    assert report[0]["status"] == "error" and "network down" in report[0]["error"]


def test_fetch_all_observations_marks_empty(monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        lambda *a, **k: pd.DataFrame(columns=["REF_AREA", "TIME_PERIOD", "OBS_VALUE"]))
    data, report = fetch_all_observations(
        [{"short_name": "a", "dataset_id": "D", "indicator_id": "I"}], country_codes={"PER"},
    )
    assert data.empty and report[0]["status"] == "empty"


def test_fetch_all_observations_skips_an_indicator_with_several_series(monkeypatch):
    def fake_fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        return pd.DataFrame([
            {"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "2.5", "UNIT_MEASURE": "PT_GDP"},
            {"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "900", "UNIT_MEASURE": "USD_K_2021"},
        ])

    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_fetch)
    specs = [
        {"short_name": "a", "dataset_id": "D", "indicator_id": "I"},
        {"short_name": "b", "dataset_id": "D", "indicator_id": "I",
         "dimensions": {"UNIT_MEASURE": "PT_GDP"}},
    ]
    data, report = fetch_all_observations(specs, country_codes={"PER"})
    assert report[0]["status"] == "error"
    assert "several series" in report[0]["error"] and "UNIT_MEASURE" in report[0]["error"]
    assert report[1]["status"] == "ok"
    assert data.to_dict("records") == [
        {"indicator_short": "b", "country_code": "PER", "year": 2020, "value": 2.5},
    ]


def test_fetch_all_observations_aggregates_cannot_trip_the_series_check(monkeypatch):
    def fake_fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        return pd.DataFrame([
            {"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0", "UNIT_MEASURE": "PT"},
            {"REF_AREA": "WLD", "TIME_PERIOD": "2020", "OBS_VALUE": "9.0", "UNIT_MEASURE": "PT"},
            {"REF_AREA": "WLD", "TIME_PERIOD": "2020", "OBS_VALUE": "8.0", "UNIT_MEASURE": "NUM"},
        ])

    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_fetch)
    data, report = fetch_all_observations(
        [{"short_name": "a", "dataset_id": "D", "indicator_id": "I"}], country_codes={"PER"},
    )
    assert report[0]["status"] == "ok"
    assert data["value"].tolist() == [1.0]


def test_fetch_all_observations_passes_most_recent(monkeypatch):
    monkeypatch.setattr(
        pipeline, "fetch_indicator_observations",
        lambda *a, **k: pd.DataFrame([
            {"REF_AREA": "PER", "TIME_PERIOD": "2020-01-01", "OBS_VALUE": "1.0"},
            {"REF_AREA": "PER", "TIME_PERIOD": "2020-02-01", "OBS_VALUE": "3.0"},
        ]),
    )
    spec = {"short_name": "a", "dataset_id": "D", "indicator_id": "I", "most_recent": True}
    data, _ = fetch_all_observations([spec], country_codes={"PER"})
    assert data["value"].tolist() == [3.0]


def test_fetch_report_rows_carry_the_query(monkeypatch):
    requested = []

    def fake_fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        requested.append((db, ind))
        if ind == "I_DOWN":
            raise RuntimeError("network down")
        if ind == "I_EMPTY":
            return pd.DataFrame(columns=["REF_AREA", "TIME_PERIOD", "OBS_VALUE"])
        return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0",
                              "UNIT_MEASURE": "PT", "SEX": "_T"}])

    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_fetch)
    specs = [
        {"short_name": "a", "dataset_id": "D1", "indicator_id": "I_OK",
         "dimensions": {"UNIT_MEASURE": "PT", "SEX": "_T"}},
        {"short_name": "b", "dataset_id": "D2", "indicator_id": "I_EMPTY"},
        {"short_name": "c", "dataset_id": "D3", "indicator_id": "I_DOWN"},
        {"short_name": "d", "dataset_id": "D1", "indicator_id": "I_OK",
         "dimensions": {"UNIT_MEASURE": "XX"}},              # no such code: an error row
    ]
    _, report = fetch_all_observations(specs, country_codes={"PER"})
    # Every outcome reports the request actually sent.
    assert [(r["dataset_id"], r["indicator_id"]) for r in report] == requested
    assert [(r["status"], r["dimensions"]) for r in report] == [
        ("ok", "UNIT_MEASURE=PT; SEX=_T"), ("empty", ""),
        ("error", ""), ("error", "UNIT_MEASURE=XX"),
    ]
    assert report[0] == {
        "short_name": "a", "dataset_id": "D1", "indicator_id": "I_OK",
        "dimensions": "UNIT_MEASURE=PT; SEX=_T", "status": "ok", "n_rows": 1, "n_countries": 1,
    }


# ── several rows per country and period: published as a mean, with a warning ─

def _tax(area, period, value, category, **other):
    return {"REF_AREA": area, "TIME_PERIOD": period, "OBS_VALUE": value,
            "UNIT_MEASURE": "PT_GDP", "REVENUE_CATEGORY": category, **other}


def _fetch_rows(rows):
    def fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        return pd.DataFrame(rows)
    return fetch


def _one_report_row(monkeypatch, rows, dimensions=None):
    """Fetch one indicator that returns `rows`: its tidy values and its report row."""
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _fetch_rows(rows))
    spec = {"short_name": "tax", "dataset_id": "D", "indicator_id": "I",
            "dimensions": dimensions or {}}
    data, report = fetch_all_observations([spec], country_codes={"PER"})
    return data["value"].tolist(), report[0]


def test_several_rows_per_country_and_period_are_published_with_a_warning(monkeypatch):
    # REVENUE_CATEGORY is not one of the dimensions the several-series check
    # refuses, so the total and its part are averaged.
    values, row = _one_report_row(monkeypatch, [
        _tax("PER", "2020", "40", "_T"), _tax("PER", "2020", "10", "T_1000"),
        _tax("PER", "2021", "41", "_T"),
    ], dimensions={"UNIT_MEASURE": "PT_GDP"})
    assert row["status"] == "ok" and values == [25.0, 41.0]     # still published
    assert row["warning"] == (
        "1 of 2 country-periods average several rows (up to 2): "
        "REVENUE_CATEGORY: T_1000, _T; "
        "select one series with `dimensions` in the theme file"
    )


def test_the_warning_names_every_column_the_rows_differ_in(monkeypatch):
    _, row = _one_report_row(monkeypatch, [
        _tax("PER", "2020", str(value), category, SECTOR=sector, OBS_STATUS="A")
        for value, (category, sector) in enumerate(
            [("_T", "S13"), ("_T", "S1311"), ("T_1000", "S13")])
    ])
    assert row["warning"].startswith(
        "1 of 1 country-periods average several rows (up to 3): "
        "REVENUE_CATEGORY: T_1000, _T; SECTOR: S13, S1311; "
    )
    assert "OBS_STATUS" not in row["warning"]             # the same on every row


def test_dimensions_that_leave_one_row_per_period_give_no_warning(monkeypatch):
    values, row = _one_report_row(monkeypatch, [
        _tax("PER", "2020", "40", "_T"), _tax("PER", "2020", "10", "T_1000"),
    ], dimensions={"UNIT_MEASURE": "PT_GDP", "REVENUE_CATEGORY": "_T"})
    assert values == [40.0] and "warning" not in row


def test_several_periods_of_one_year_give_no_warning(monkeypatch):
    # Two months are two periods: their yearly mean is by design.
    values, row = _one_report_row(monkeypatch, [
        _tax("PER", "2020-01-01", "1", "_T"), _tax("PER", "2020-02-01", "3", "_T"),
    ])
    assert values == [2.0] and "warning" not in row


def test_aggregate_areas_cannot_cause_a_warning(monkeypatch):
    values, row = _one_report_row(monkeypatch, [
        _tax("PER", "2020", "40", "_T"),
        _tax("WLD", "2020", "30", "_T"), _tax("WLD", "2020", "5", "T_1000"),
    ])
    assert values == [40.0] and "warning" not in row


def test_rows_without_a_value_cannot_cause_a_warning(monkeypatch):
    values, row = _one_report_row(monkeypatch, [
        _tax("PER", "2020", "40", "_T"), _tax("PER", "2020", None, "T_1000"),
    ])
    assert values == [40.0] and "warning" not in row


def test_rows_that_no_column_tells_apart_are_reported_as_such(monkeypatch):
    values, row = _one_report_row(monkeypatch, [
        _tax("PER", "2020", "10", "_T"), _tax("PER", "2020", "20", "_T"),
    ])
    assert values == [15.0]
    assert row["warning"] == (
        "1 of 1 country-periods average several rows (up to 2): "
        "no column tells the rows apart"
    )


def test_the_warning_reaches_the_metadata_pin(monkeypatch, selection, folder_board):
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _fetch_rows([
        _tax("PER", "2020", "40", "_T"), _tax("PER", "2020", "10", "T_1000"),
    ]))
    result = run_theme(_entry(selection, "planet"), selection, _ref(), folder_board)
    assert result.ok
    row = folder_board.pin_read("cpf_metadata_planet")["fetch_report"][0]
    assert row["status"] == "ok" and "REVENUE_CATEGORY: T_1000, _T" in row["warning"]


def test_fetch_all_observations_respects_limit(monkeypatch):
    calls = []

    def fake_fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        calls.append(ind)
        return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}])

    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_fetch)
    _, report = fetch_all_observations(_specs(3), country_codes={"PER"}, limit=2)
    assert calls == ["I0", "I1"]                          # only the first two specs fetched
    assert [r["short_name"] for r in report] == ["i0", "i1"]


def test_fetch_all_observations_limit_none_runs_all(monkeypatch):
    monkeypatch.setattr(
        pipeline, "fetch_indicator_observations",
        lambda *a, **k: pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}]),
    )
    _, report = fetch_all_observations(_specs(3), country_codes={"PER"})   # default limit=None
    assert len(report) == 3


def test_on_progress_called_once_per_spec_including_errors(monkeypatch):
    def fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        if ind == "I1":
            raise RuntimeError("boom")
        return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}])

    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fetch)
    events = []
    fetch_all_observations(_specs(3), country_codes={"PER"}, on_progress=events.append)
    assert [e["i"] for e in events] == [1, 2, 3]
    assert all(e["n"] == 3 for e in events)
    assert [e["status"] for e in events] == ["ok", "error", "ok"]
    assert events[1]["short_name"] == "i1" and events[1]["n_rows"] == 0


@pytest.mark.parametrize("raw,expected", [
    (None, None), ("", None), ("  ", None), ("0", None),
    ("-3", None), ("abc", None), ("5", 5), ("1", 1),
])
def test_resolve_indicator_limit(raw, expected):
    assert resolve_indicator_limit(raw) == expected


# ── the years to publish (CPF_TIME_FROM / CPF_TIME_TO) ──────────────────────

@pytest.fixture
def refresh_2026(monkeypatch):
    """Fix the refresh year, which is otherwise today's."""
    monkeypatch.setattr(pipeline, "refresh_year", lambda: 2026)


def test_refresh_year_is_the_current_utc_year():
    before = datetime.now(timezone.utc).year
    assert pipeline.refresh_year() in {before, datetime.now(timezone.utc).year}


@pytest.mark.parametrize("raw_from,raw_to,expected", [
    (None, None, (2000, 2026)), ("", "  ", (2000, 2026)),
    ("2010", None, (2010, 2026)), (None, "2020", (2000, 2020)),
    (" 2015 ", "2020\n", (2015, 2020)), ("2020", "2020", (2020, 2020)),
])
def test_resolve_time_window(refresh_2026, raw_from, raw_to, expected):
    assert pipeline.resolve_time_window(raw_from, raw_to) == expected


@pytest.mark.parametrize("raw_from,raw_to,message", [
    ("20x0", None, "CPF_TIME_FROM must be a four-digit year, got '20x0'"),
    ("99", None, "CPF_TIME_FROM must be a four-digit year, got '99'"),
    # Both APIs compare a full date as text, which drops periods: years only.
    (None, "2026-12-08", "CPF_TIME_TO must be a four-digit year, got '2026-12-08'"),
    ("2030", None, r"CPF_TIME_FROM \(2030\) is after the end year \(2026\)"),
    ("2021", "2020", r"CPF_TIME_FROM \(2021\) is after the end year \(2020\)"),
])
def test_resolve_time_window_rejects_a_bad_year(refresh_2026, raw_from, raw_to, message):
    with pytest.raises(ValueError, match=message):
        pipeline.resolve_time_window(raw_from, raw_to)


def _window_recording_fetch(windows):
    def fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        windows.append((time_from, time_to))
        return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}])
    return fetch


@pytest.mark.parametrize("backend,fetch_name", [
    ("legacy", "fetch_indicator_observations"), ("portal", "fetch_portal_observations"),
])
def test_fetch_all_observations_sends_the_start_and_the_end_year(monkeypatch, backend,
                                                                 fetch_name):
    # Both Data360 APIs ignore a start year sent without an end year.
    windows = []
    monkeypatch.setattr(pipeline, fetch_name, _window_recording_fetch(windows))
    fetch_all_observations(_specs(2), country_codes={"PER"}, time_from=2010, time_to=2021,
                           backend=backend)
    assert windows == [(2010, 2021), (2010, 2021)]


def test_fetch_all_observations_ends_at_the_refresh_year_by_default(monkeypatch, refresh_2026):
    windows = []
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        _window_recording_fetch(windows))
    fetch_all_observations(_specs(1), country_codes={"PER"})
    assert windows == [(2000, 2026)]


def _fetch_years(*years):
    """A fetch that ignores the window, as both APIs do for a malformed year."""
    def fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": str(year), "OBS_VALUE": "1.0"}
                             for year in years])
    return fetch


def test_fetch_all_observations_drops_years_outside_the_window(monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        _fetch_years(1999, 2000, 2026, 2027))
    data, report = fetch_all_observations(_specs(1), country_codes={"PER"},
                                          time_from=2000, time_to=2026)
    assert data["year"].tolist() == [2000, 2026]          # both ends are included
    assert report[0]["n_rows"] == 2 and report[0]["status"] == "ok"


def test_an_indicator_with_no_year_in_the_window_is_empty(monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _fetch_years(1990, 1995))
    data, report = fetch_all_observations(_specs(1), country_codes={"PER"},
                                          time_from=2000, time_to=2026)
    assert data.empty
    assert (report[0]["status"], report[0]["n_rows"], report[0]["n_countries"]) == ("empty", 0, 0)


OTHER_URL = "https://data360.example.org/data360/data"


@pytest.mark.parametrize("raw,expected", [
    (None, DATA_URL), ("", DATA_URL), ("  ", DATA_URL),
    (OTHER_URL, OTHER_URL), (f"  {OTHER_URL}\n", OTHER_URL),
    ("http://localhost:8080/data", "http://localhost:8080/data"),
])
def test_resolve_data360_url(raw, expected):
    assert resolve_data360_url(raw) == expected


@pytest.mark.parametrize("raw", ["data360api.worldbank.org/data360/data", "ftp://x/data"])
def test_resolve_data360_url_rejects_non_http(raw):
    with pytest.raises(ValueError, match="CPF_DATA360_URL must be an http"):
        resolve_data360_url(raw)


def _url_recording_fetch(urls):
    def fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        urls.append(base_url)
        return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}])
    return fetch


def test_fetch_all_observations_uses_default_data_url(monkeypatch):
    urls = []
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _url_recording_fetch(urls))
    fetch_all_observations(_specs(2), country_codes={"PER"})
    assert urls == [DATA_URL, DATA_URL]


def test_fetch_all_observations_sends_given_data_url(monkeypatch):
    urls = []
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _url_recording_fetch(urls))
    fetch_all_observations(_specs(2), country_codes={"PER"}, data_url=OTHER_URL)
    assert urls == [OTHER_URL, OTHER_URL]


# ── the Data360 backend (CPF_DATA360_BACKEND) ───────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    (None, "legacy"), ("", "legacy"), ("  ", "legacy"),
    ("legacy", "legacy"), ("portal", "portal"), (" Portal\n", "portal"),
])
def test_resolve_data360_backend(raw, expected):
    assert resolve_data360_backend(raw) == expected


def test_resolve_data360_backend_rejects_an_unknown_name():
    with pytest.raises(ValueError, match="CPF_DATA360_BACKEND must be one of .*got 'portl'"):
        resolve_data360_backend("portl")


@pytest.mark.parametrize("raw,backend,expected", [
    (None, "legacy", DATA_URL), ("", "portal", PORTAL_DATA_URL),
    (OTHER_URL, "portal", OTHER_URL),
])
def test_resolve_data360_url_defaults_to_the_backends_endpoint(raw, backend, expected):
    assert resolve_data360_url(raw, backend) == expected


def _other_backend(*args, **kwargs):
    raise AssertionError("the fetch of the backend not selected was called")


def test_portal_backend_fetches_with_the_portal_client(monkeypatch):
    urls = []
    monkeypatch.setattr(pipeline, "fetch_portal_observations", _url_recording_fetch(urls))
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _other_backend)
    data, report = fetch_all_observations(_specs(2), country_codes={"PER"}, backend="portal")
    assert urls == [PORTAL_DATA_URL, PORTAL_DATA_URL]     # the portal's own default endpoint
    assert [r["status"] for r in report] == ["ok", "ok"]
    assert data["value"].tolist() == [1.0, 1.0]


def test_default_backend_fetches_with_the_legacy_client(monkeypatch):
    urls = []
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _url_recording_fetch(urls))
    monkeypatch.setattr(pipeline, "fetch_portal_observations", _other_backend)
    _, report = fetch_all_observations(_specs(1), country_codes={"PER"})
    assert urls == [DATA_URL] and report[0]["status"] == "ok"


def test_portal_backend_sends_given_data_url(monkeypatch):
    urls = []
    monkeypatch.setattr(pipeline, "fetch_portal_observations", _url_recording_fetch(urls))
    fetch_all_observations(_specs(1), country_codes={"PER"}, data_url=OTHER_URL,
                           backend="portal")
    assert urls == [OTHER_URL]


def test_unknown_backend_is_refused_not_fetched_from_another(monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _other_backend)
    monkeypatch.setattr(pipeline, "fetch_portal_observations", _other_backend)
    with pytest.raises(KeyError, match="portl"):
        fetch_all_observations(_specs(1), country_codes={"PER"}, data_url=OTHER_URL,
                               backend="portl")


def test_make_fetch_progress_writes_stderr(capsys):
    make_fetch_progress()({"i": 1, "n": 3, "short_name": "a", "status": "ok", "n_rows": 5})
    captured = capsys.readouterr()
    assert captured.out == ""                             # nothing on stdout
    assert "[fetch] 1/3 a" in captured.err and "(5 rows)" in captured.err


def test_make_fetch_progress_writes_log_file(tmp_path):
    log = tmp_path / "fetch.log"
    log.write_text("stale from a previous run\n", encoding="utf-8")
    cb = make_fetch_progress(str(log))                    # truncates on creation
    cb({"i": 1, "n": 2, "short_name": "a", "status": "ok", "n_rows": 5})
    cb({"i": 2, "n": 2, "short_name": "b", "status": "empty", "n_rows": 0})
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines == ["[fetch] 1/2 a -> ok (5 rows)", "[fetch] 2/2 b -> empty (0 rows)"]


def test_assemble_data_matches_load_raw_data_contract():
    tidy = pd.DataFrame({
        "indicator_short": ["cereal_yield"], "country_code": ["PER"],
        "year": [2020], "value": [4000.0],
    })
    metadata = {"cereal_yield": {
        "sector": "Agriculture", "full_name": "Cereal yield (kg per hectare)",
        "direction": "higher_is_better", "sub_category": "Production", "label": "Cereal yield",
    }}
    out = assemble_data(tidy, _ref(), metadata)
    assert list(out.columns) == RAW_COLUMNS + ["region_code", "income_group_code"]
    row = out.iloc[0]
    assert row["sector"] == "Agriculture"
    assert row["indicator"] == "Cereal yield (kg per hectare)"
    assert row["country"] == "Peru"
    assert row["region_code"] == "LCN" and row["income_group_code"] == "UMC"


def _sel():
    meta = {
        "a": {"direction": "higher_is_better", "sector": "Agriculture",
              "full_name": "A", "sub_category": "G", "label": "A"},
        "b": {"direction": "lower_is_better", "sector": "Water",
              "full_name": "B", "sub_category": "H", "label": "B"},
    }
    records = [
        {"short_name": "a", "indicator_id": "IA", "full_name": "A", "sector": "Agriculture",
         "direction": "higher_is_better", "sub_category": "G", "label": "A"},
        {"short_name": "b", "indicator_id": "IB", "full_name": "B", "sector": "Water",
         "direction": "lower_is_better", "sub_category": "H", "label": "B"},
    ]
    fetch_specs = [
        {"short_name": "a", "dataset_id": "D", "indicator_id": "IA"},
        {"short_name": "b", "dataset_id": "D", "indicator_id": "IB"},
    ]
    return IndicatorSelection(selection=["a", "b"], metadata=meta,
                              fetch_specs=fetch_specs, records=records)


def test_build_snapshot_payload_drops_indicators_without_data():
    data = pd.DataFrame({"indicator_short": ["a"], "country_code": ["PER"],
                         "year": [2020], "value": [1.0]})
    payload = build_snapshot_payload(
        _sel(), data, report=[{"short_name": "b", "status": "empty"}],
        theme="planet", n_ref_countries=1, generated_at="2026-07-15T00:00:00+00:00",
    )
    # 'b' returned no data → dropped from selection and records, kept in metadata.
    assert payload["selection"] == ["a"]
    assert [r["short_name"] for r in payload["records"]] == ["a"]
    # indicator_id must survive the `present` filter — it is what /indicators serves.
    assert payload["records"][0]["indicator_id"] == "IA"
    assert set(payload["indicator_metadata"]) == {"a", "b"}
    assert payload["theme"] == "planet"
    assert "pillar" not in payload
    assert payload["n_countries_reference"] == 1


def test_build_snapshot_payload_keeps_list_order_of_surviving_records():
    # List order is display order, and it is not alphabetical here.
    meta = {s: {"direction": "higher_is_better", "sector": "S", "full_name": s,
                "sub_category": "G", "label": s, "sector_mean": True}
            for s in ["zeta", "alpha", "mu", "beta"]}
    records = [{"short_name": s, "indicator_id": s.upper(), "full_name": s, "sector": "S",
                "direction": "higher_is_better", "sub_category": "G", "label": s}
               for s in meta]
    sel = IndicatorSelection(selection=list(meta), metadata=meta, fetch_specs=[],
                             records=records)
    data = pd.DataFrame({"indicator_short": ["beta", "zeta", "mu"], "country_code": ["PER"] * 3,
                         "year": [2020] * 3, "value": [1.0] * 3})
    payload = build_snapshot_payload(sel, data, [], "planet", 1, "2026-09-25T00:00:00+00:00")
    assert [r["short_name"] for r in payload["records"]] == ["zeta", "mu", "beta"]
    assert payload["selection"] == ["zeta", "mu", "beta"]
    assert payload["indicator_metadata"]["alpha"]["sector_mean"] is True


# ── multi-theme runs ──────────────────────────────────────────────────────

def fake_data360(no_data=(), failing=()):
    """
    A fetch_indicator_observations stand-in: one PER row per indicator, except
    `no_data` (no rows) and `failing` (raises, as an HTTP 400 would).
    """
    def fetch(db, ind, time_from=None, time_to=None, session=None, base_url=None):
        if ind in failing:
            raise RuntimeError("400 Client Error: Bad Request")
        if ind in no_data:
            return pd.DataFrame(columns=["REF_AREA", "TIME_PERIOD", "OBS_VALUE"])
        return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}])
    return fetch


def _entry(selection, theme_id):
    return next(t for t in selection.themes if t["id"] == theme_id)


def test_run_theme_publishes_both_pins(monkeypatch, selection, folder_board):
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
    result = run_theme(_entry(selection, "planet"), selection, _ref(), folder_board,
                       generated_at="2026-09-25T00:00:00+00:00")
    assert result.ok and result.error is None
    assert (result.observations_pin, result.metadata_pin) == (
        "cpf_observations_planet", "cpf_metadata_planet")
    meta = folder_board.pin_read("cpf_metadata_planet")
    assert meta["theme"] == "planet"
    assert meta["generated_at"] == result.generated_at == "2026-09-25T00:00:00+00:00"
    assert meta["indicator_metadata"]["total_ghg_emissions"]["sector_mean"] is False
    assert [r["short_name"] for r in meta["records"]] == [
        "cereal_yield", "food_price_inflation", "consecutive_dry_days",
        "total_ghg_emissions", "safely_managed_drinking_water",
    ]
    # The fetch report reaches the pin with each indicator's query.
    assert meta["fetch_report"][0] == {
        "short_name": "cereal_yield", "dataset_id": "WB_WDI",
        "indicator_id": "WB_WDI_AG_YLD_CREL_KG", "dimensions": "",
        "status": "ok", "n_rows": 1, "n_countries": 1,
    }
    obs = folder_board.pin_read("cpf_observations_planet")
    assert list(obs.columns) == RAW_COLUMNS + ["region_code", "income_group_code"]
    assert len(obs) == result.n_rows == 5


def test_run_theme_fetches_from_given_data_url(monkeypatch, selection, folder_board):
    urls = []
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _url_recording_fetch(urls))
    result = run_theme(_entry(selection, "planet"), selection, _ref(), folder_board,
                       data_url=OTHER_URL)
    assert result.ok
    assert urls and set(urls) == {OTHER_URL}


def test_run_theme_fetches_through_the_given_backend(monkeypatch, selection, folder_board):
    urls = []
    monkeypatch.setattr(pipeline, "fetch_portal_observations", _url_recording_fetch(urls))
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _other_backend)
    result = run_theme(_entry(selection, "planet"), selection, _ref(), folder_board,
                       backend="portal")
    assert result.ok and result.n_rows == 5
    assert urls and set(urls) == {PORTAL_DATA_URL}


def test_run_theme_fetches_the_given_years(monkeypatch, selection, folder_board):
    windows = []
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        _window_recording_fetch(windows))
    result = run_theme(_entry(selection, "planet"), selection, _ref(), folder_board,
                       time_from=2010, time_to=2021)
    assert result.ok
    assert windows and set(windows) == {(2010, 2021)}


def test_same_short_name_in_two_themes_stays_per_theme(monkeypatch, selection, folder_board):
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
    for theme_id in ("planet", "infrastructure"):
        assert run_theme(_entry(selection, theme_id), selection, _ref(), folder_board).ok
    short = "safely_managed_drinking_water"
    planet = folder_board.pin_read("cpf_metadata_planet")["indicator_metadata"][short]
    infra = folder_board.pin_read("cpf_metadata_infrastructure")["indicator_metadata"][short]
    assert (planet["label"], infra["label"]) == (
        "Safely managed drinking water services", "Safe drinking water")
    infra_obs = folder_board.pin_read("cpf_observations_infrastructure")
    assert set(infra_obs["sector"]) == {"Energy", "Water", "ICT and digital"}


def test_theme_with_an_empty_sector_is_not_published(monkeypatch, selection, folder_board):
    # Infrastructure's only Water indicator returns nothing → its Water sector is empty.
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        fake_data360(no_data={"WB_WDI_SH_H2O_SMDW_ZS"}))
    result = run_theme(_entry(selection, "infrastructure"), selection, _ref(), folder_board)
    assert not result.ok
    assert "no indicator data for sector(s): ['Water']" in result.error
    assert "failed to fetch" not in result.error  # no data, but no fetch error either
    assert folder_board.pin_list() == []


def test_empty_sector_error_names_its_fetch_failures(monkeypatch, selection, folder_board):
    # A wrong CPF_DATA360_URL fails every fetch; the theme error must show the
    # fetch error, not only that sectors are empty. Energy is empty without an
    # error, Water's fetch fails, ICT has data.
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        fake_data360(no_data={"WB_WDI_EG_ELC_ACCS_ZS"},
                                     failing={"WB_WDI_SH_H2O_SMDW_ZS"}))
    result = run_theme(_entry(selection, "infrastructure"), selection, _ref(), folder_board)
    assert not result.ok
    assert result.error == (
        "ValueError: no indicator data for sector(s): ['Energy', 'Water']; "
        "1 of their 2 indicators failed to fetch, first: "
        "RuntimeError: 400 Client Error: Bad Request"
    )
    assert folder_board.pin_list() == []


def test_theme_failing_validation_is_not_published(monkeypatch, selection, folder_board):
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
    broken = dict(selection.themes[0], file="themes/missing.yaml")
    result = run_theme(broken, selection, _ref(), folder_board)
    assert not result.ok and "FileNotFoundError" in result.error
    assert folder_board.pin_list() == []


def test_theme_file_outside_the_selection_is_not_read(monkeypatch, selection, folder_board,
                                                      tmp_path):
    # The file's content must not surface in the error the report prints.
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
    secret = tmp_path / "secret.env"
    secret.write_text("SENTINEL=1\n", encoding="utf-8")
    result = run_theme(dict(selection.themes[0], file=str(secret)), selection, _ref(),
                       folder_board)
    assert not result.ok and "must be relative to the selection root" in result.error
    assert "SENTINEL" not in result.error
    assert folder_board.pin_list() == []


def test_limit_checks_only_the_sectors_it_fetched(monkeypatch, selection, folder_board):
    # CPF_MAX_INDICATORS=2 fetches only Agriculture; the untouched sectors do not fail it.
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
    result = run_theme(_entry(selection, "planet"), selection, _ref(), folder_board, limit=2)
    assert result.ok
    assert folder_board.pin_read("cpf_metadata_planet")["selection"] == [
        "cereal_yield", "food_price_inflation"]


THEMES = [
    {"id": "planet", "name": "Planet", "file": "themes/planet.yaml"},
    {"id": "infrastructure", "name": "Infrastructure", "file": "themes/infrastructure.yaml"},
]


def _published(theme_id, owner="", at="2026-09-25T10:00:00+00:00"):
    return ThemeResult(theme_id=theme_id, theme_name=theme_id.title(), ok=True,
                       observations_pin=f"{owner}cpf_observations_{theme_id}",
                       metadata_pin=f"{owner}cpf_metadata_{theme_id}", generated_at=at)


def test_build_index_lists_names_as_written_in_index_order():
    index = build_index(
        None, THEMES,
        [_published("infrastructure", "sync_owner/"), _published("planet", "sync_owner/")],
        "sync_owner/cpf_country_reference", "2026-09-25T10:05:00+00:00",
    )
    assert index == {
        "schema_version": 1,
        "generated_at": "2026-09-25T10:05:00+00:00",
        "reference_pin": "sync_owner/cpf_country_reference",
        "themes": [
            {"theme_id": "planet", "theme_name": "Planet", "order": 1,
             "observations_pin": "sync_owner/cpf_observations_planet",
             "metadata_pin": "sync_owner/cpf_metadata_planet",
             "generated_at": "2026-09-25T10:00:00+00:00"},
            {"theme_id": "infrastructure", "theme_name": "Infrastructure", "order": 2,
             "observations_pin": "sync_owner/cpf_observations_infrastructure",
             "metadata_pin": "sync_owner/cpf_metadata_infrastructure",
             "generated_at": "2026-09-25T10:00:00+00:00"},
        ],
    }


def test_build_index_keeps_the_previous_entry_of_a_failed_or_skipped_theme():
    previous = build_index(None, list(reversed(THEMES)),
                           [_published("planet", at="old"), _published("infrastructure", at="old")],
                           "cpf_country_reference", "old")
    failed = ThemeResult(theme_id="infrastructure", theme_name="Infrastructure", ok=False,
                         error="ValueError: boom")
    index = build_index(previous, THEMES, [_published("planet", at="new"), failed],
                        "cpf_country_reference", "new")
    assert [(t["theme_id"], t["order"], t["generated_at"]) for t in index["themes"]] == [
        ("planet", 1, "new"), ("infrastructure", 2, "old"),   # order re-numbered from THEMES
    ]
    # CPF_THEMES skipped planet: no result at all, previous entry kept.
    index = build_index(previous, THEMES, [], "cpf_country_reference", "new")
    assert [t["generated_at"] for t in index["themes"]] == ["old", "old"]


def test_build_index_drops_themes_no_longer_listed():
    previous = build_index(None, THEMES, [_published("planet"), _published("infrastructure")],
                           "cpf_country_reference", "old")
    index = build_index(previous, THEMES[:1], [], "cpf_country_reference", "new")
    assert [t["theme_id"] for t in index["themes"]] == ["planet"]


def test_build_index_leaves_out_a_new_theme_that_failed():
    failed = ThemeResult(theme_id="infrastructure", theme_name="Infrastructure", ok=False,
                         error="ValueError: boom")
    index = build_index(None, THEMES, [_published("planet"), failed], "cpf_country_reference", "t")
    assert [t["theme_id"] for t in index["themes"]] == ["planet"]


@pytest.mark.parametrize("raw,expected", [
    (None, None), ("", None), (" , ", None),
    ("planet", ["planet"]), (" planet , infrastructure ", ["planet", "infrastructure"]),
])
def test_resolve_theme_filter(raw, expected):
    assert resolve_theme_filter(raw) == expected


def test_select_themes_keeps_index_order_and_rejects_unknown_ids():
    assert [t["id"] for t in select_themes(THEMES, ["infrastructure", "planet"])] == [
        "planet", "infrastructure"]
    assert select_themes(THEMES, None) == THEMES
    with pytest.raises(ValueError, match=r"unknown theme id\(s\) in CPF_THEMES: \['people'\]"):
        select_themes(THEMES, ["people"])


@pytest.mark.parametrize("board,limit,only,allow,refused", [
    ("connect", 5, None, None, True),
    ("connect", None, ["planet"], None, True),
    ("connect", None, ["planet"], "1", False),
    ("connect", None, None, None, False),
    ("folder", 5, ["planet"], None, False),
])
def test_check_partial_publish(board, limit, only, allow, refused):
    if refused:
        with pytest.raises(RuntimeError, match="CPF_ALLOW_PARTIAL_PUBLISH=1"):
            check_partial_publish(board, limit, only, allow)
    else:
        check_partial_publish(board, limit, only, allow)


# ── main(): the whole run against a folder board ──────────────────────────

@pytest.fixture
def run_env(monkeypatch, tmp_path):
    """Env for main() on a folder board; the board records the order of its writes."""
    # Unversioned: two runs within one second would otherwise leave pin_read()
    # choosing between versions with the same timestamp.
    board = pins.board_folder(tmp_path / "pins", versioned=False)
    board.written = []
    write = board.pin_write

    def recording_write(x, name, **kwargs):
        board.written.append(name)
        return write(x, name, **kwargs)

    board.pin_write = recording_write
    monkeypatch.setattr(pipeline, "get_board", lambda: board)
    monkeypatch.setenv("CPF_SELECTION_DIR", str(SELECTION_DIR))
    monkeypatch.setenv("CPF_PINS_BOARD", "folder")
    for var in ("CPF_THEMES", "CPF_MAX_INDICATORS", "CPF_ALLOW_PARTIAL_PUBLISH",
                "CPF_FETCH_PROGRESS_LOG", "CPF_DATA360_BACKEND", "CPF_DATA360_URL",
                "CPF_TIME_FROM", "CPF_TIME_TO"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(pipeline, "fetch_reference_payloads", lambda session=None: {})
    monkeypatch.setattr(pipeline, "load_country_reference", lambda payloads: _ref())
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
    return board


def test_main_publishes_every_theme_then_the_index(run_env):
    results = pipeline.main()
    assert [r.theme_id for r in results] == ["planet", "infrastructure"]
    index = run_env.pin_read("cpf_themes")
    assert index["reference_pin"] == "cpf_country_reference"
    assert [(t["theme_id"], t["order"], t["observations_pin"]) for t in index["themes"]] == [
        ("planet", 1, "cpf_observations_planet"),
        ("infrastructure", 2, "cpf_observations_infrastructure"),
    ]
    assert run_env.written == [
        "cpf_observations_planet", "cpf_metadata_planet",
        "cpf_observations_infrastructure", "cpf_metadata_infrastructure",
        "cpf_country_reference", "cpf_themes",                  # the index is written last
    ]


def test_main_isolates_a_failing_theme_and_raises_at_the_end(monkeypatch, run_env):
    pipeline.main()
    before = run_env.pin_read("cpf_themes")["themes"]
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        fake_data360(no_data={"WB_WDI_EG_ELC_ACCS_ZS"}))
    with pytest.raises(RuntimeError, match="infrastructure: ValueError: no indicator data"):
        pipeline.main()
    after = run_env.pin_read("cpf_themes")["themes"]
    assert after[1] == before[1]                                   # previous entry kept as it was
    assert after[0]["generated_at"] > before[0]["generated_at"]    # planet was republished
    assert run_env.written[-2:] == ["cpf_country_reference", "cpf_themes"]


def test_main_cpf_themes_restricts_the_run(monkeypatch, run_env):
    monkeypatch.setenv("CPF_THEMES", "infrastructure")
    results = pipeline.main()
    assert [r.theme_id for r in results] == ["infrastructure"]
    assert [t["theme_id"] for t in run_env.pin_read("cpf_themes")["themes"]] == ["infrastructure"]


def test_main_fetches_through_the_backend_the_env_names(monkeypatch, run_env):
    urls = []
    monkeypatch.setenv("CPF_DATA360_BACKEND", "portal")
    monkeypatch.setattr(pipeline, "fetch_portal_observations", _url_recording_fetch(urls))
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _other_backend)
    results = pipeline.main()
    assert [r.ok for r in results] == [True, True]
    assert urls and set(urls) == {PORTAL_DATA_URL}


def test_main_rejects_an_unknown_backend_before_writing_anything(monkeypatch, run_env):
    monkeypatch.setenv("CPF_DATA360_BACKEND", "portl")
    with pytest.raises(ValueError, match="CPF_DATA360_BACKEND"):
        pipeline.main()
    assert run_env.written == []


def test_main_fetches_the_years_the_env_names(monkeypatch, run_env):
    windows = []
    monkeypatch.setenv("CPF_TIME_FROM", "2010")
    monkeypatch.setenv("CPF_TIME_TO", "2021")
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        _window_recording_fetch(windows))
    results = pipeline.main()
    assert [r.ok for r in results] == [True, True]
    assert windows and set(windows) == {(2010, 2021)}


def test_main_fetches_from_2000_to_the_refresh_year_by_default(monkeypatch, run_env,
                                                               refresh_2026):
    windows = []
    monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                        _window_recording_fetch(windows))
    pipeline.main()
    assert windows and set(windows) == {(2000, 2026)}


def test_main_rejects_a_bad_year_before_writing_anything(monkeypatch, run_env):
    monkeypatch.setenv("CPF_TIME_TO", "2026-12-08")
    with pytest.raises(ValueError, match="CPF_TIME_TO must be a four-digit year"):
        pipeline.main()
    assert run_env.written == []


def test_main_prints_the_warning_of_each_indicator(monkeypatch, run_env, capsys):
    monkeypatch.setenv("CPF_THEMES", "planet")
    monkeypatch.setattr(pipeline, "fetch_indicator_observations", _fetch_rows([
        _tax("PER", "2020", "40", "_T"), _tax("PER", "2020", "10", "T_1000"),
    ]))
    pipeline.main()
    warnings = [line for line in capsys.readouterr().out.splitlines() if "WARNING" in line]
    assert len(warnings) == 5                             # one per planet indicator
    assert warnings[0].startswith(
        "[refresh] theme planet: WARNING cereal_yield: 1 of 1 country-periods average")


def test_main_refuses_a_partial_publish_to_connect(monkeypatch, run_env):
    monkeypatch.setenv("CPF_PINS_BOARD", "connect")
    monkeypatch.setenv("CPF_THEMES", "planet")
    with pytest.raises(RuntimeError, match="Refusing to publish a PARTIAL run"):
        pipeline.main()
