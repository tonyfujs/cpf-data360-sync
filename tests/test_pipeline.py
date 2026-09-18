"""Tests for cpf_sync/pipeline.py orchestration helpers (Data360 fetch is mocked)."""

import pandas as pd
import pytest

from cpf_sync import pipeline
from cpf_sync.indicator_yaml import IndicatorSelection
from cpf_sync.pipeline import (
    RAW_COLUMNS,
    assemble_data,
    build_snapshot_payload,
    fetch_all_observations,
    make_fetch_progress,
    resolve_indicator_limit,
)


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
    def fake_fetch(db, ind, time_from=None, session=None):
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


def test_fetch_all_observations_respects_limit(monkeypatch):
    calls = []

    def fake_fetch(db, ind, time_from=None, session=None):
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
    def fetch(db, ind, time_from=None, session=None):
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
        pillar="planet", n_ref_countries=1, generated_at="2026-07-15T00:00:00+00:00",
    )
    # 'b' returned no data → dropped from selection and records, kept in metadata.
    assert payload["selection"] == ["a"]
    assert [r["short_name"] for r in payload["records"]] == ["a"]
    # indicator_id must survive the `present` filter — it is what /indicators serves.
    assert payload["records"][0]["indicator_id"] == "IA"
    assert set(payload["indicator_metadata"]) == {"a", "b"}
    assert payload["pillar"] == "planet"
    assert payload["n_countries_reference"] == 1
