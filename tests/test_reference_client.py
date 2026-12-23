"""Tests for cpf_sync/reference_client.py using a fake HTTP session (no network)."""

import pytest
import requests

from cpf_sync.reference_client import (
    FMR_STRUCTURES,
    fetch_reference_payloads,
    fetch_structure,
    fmr_variable,
    resolve_fmr_structures,
)


@pytest.fixture(autouse=True)
def _no_fmr_variables(monkeypatch):
    """The defaults apply unless a test sets a variable itself."""
    for name in FMR_STRUCTURES:
        monkeypatch.delenv(fmr_variable(name), raising=False)


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self._status = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self._status >= 400:
            raise requests.HTTPError(f"{self._status} Client Error:  for url: ...")


class _FakeSession:
    def __init__(self, missing=()):
        self.calls = []
        self.missing = missing  # paths the FMR does not hold

    def get(self, url, params=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {})})
        if any(url.endswith("/" + path) for path in self.missing):
            return _Resp({}, status=404)
        # Echo the path tail so the test can identify which structure was asked.
        return _Resp({"_url": url, "_format": params.get("format")})


def test_fetch_structure_builds_url_and_requests_fusion_json():
    sess = _FakeSession()
    out = fetch_structure("codelist/WB/CL_REF_ECONOMY/1.0.0", session=sess)
    assert sess.calls[0]["url"].endswith("/codelist/WB/CL_REF_ECONOMY/1.0.0")
    assert sess.calls[0]["params"]["format"] == "fusion-json"
    assert out["_format"] == "fusion-json"


def test_fetch_reference_payloads_returns_all_five_keys():
    sess = _FakeSession()
    payloads = fetch_reference_payloads(session=sess)
    assert set(payloads) == set(FMR_STRUCTURES)
    # Each payload came from the correct FMR path.
    for name, path in FMR_STRUCTURES.items():
        assert payloads[name]["_url"].endswith("/" + path)
    assert len(sess.calls) == 5


def test_structure_paths_are_the_expected_five():
    assert FMR_STRUCTURES == {
        "economies": "codelist/WB/CL_REF_ECONOMY/1.0.0",
        "regions": "codelist/WB/CL_AREA/2.0.0",
        "income_groups": "codelist/WB/CL_REF_INCOME_LEVEL/1.0.0",
        "region_classification": "hierarchy/WB/H_WB_REGIONS/2.1",
        "income_classification": "hierarchy/WB/H_WB_INCOME/2.0",
    }


# ── CPF_FMR_* variables ───────────────────────────────────────────────────

def test_variable_names():
    assert [fmr_variable(name) for name in FMR_STRUCTURES] == [
        "CPF_FMR_ECONOMIES",
        "CPF_FMR_REGIONS",
        "CPF_FMR_INCOME_GROUPS",
        "CPF_FMR_REGION_CLASSIFICATION",
        "CPF_FMR_INCOME_CLASSIFICATION",
    ]


@pytest.mark.parametrize("env", [{}, {"CPF_FMR_ECONOMIES": ""}, {"CPF_FMR_ECONOMIES": "  "}])
def test_unset_or_blank_variables_mean_the_defaults(env):
    assert resolve_fmr_structures(env) == FMR_STRUCTURES


@pytest.mark.parametrize("name, path", [
    ("economies", "codelist/WB/CL_REF_ECONOMY/1.1.0"),
    ("regions", "codelist/WB.DATA360/CL_OTHER-AREA/3.0.0"),
    ("income_groups", "codelist/WB/CL_REF_INCOME_LEVEL/2.0.0-draft"),
    ("region_classification", "hierarchy/WB/H_WB_REGIONS/2.1.0"),
    ("income_classification", "hierarchy/WB/H_WB_INCOME/39.0"),
])
def test_a_variable_replaces_only_its_own_path(name, path):
    resolved = resolve_fmr_structures({fmr_variable(name): f" {path} "})
    assert resolved == {**FMR_STRUCTURES, name: path}


@pytest.mark.parametrize("value", [
    "1.0.0",                                       # a version alone
    "WB/CL_REF_ECONOMY/1.0.0",                     # no structure type
    "hierarchy/WB/H_WB_REGIONS/2.1",               # the wrong structure type
    "/codelist/WB/CL_REF_ECONOMY/1.0.0",
    "codelist/WB/CL_REF_ECONOMY/1.0.0/",
    "codelist/WB/CL_REF_ECONOMY/1.0.0?detail=full",
    "codelist/WB/../1.0.0",
    "codelist/WB/CL_REF_ECONOMY/1.0.0+1.1.0",      # two versions
    "codelist/WB/CL_REF_ECONOMY/1",
    "codelist/WB/CL_REF_ECONOMY/~",                # not one exact version
    "codelist/WB/CL_REF_ECONOMY/latest",
    "codelist/WB/CL_REF_ECONOMY/all",
])
def test_a_bad_value_raises_and_names_the_variable(value):
    with pytest.raises(ValueError, match="CPF_FMR_ECONOMIES"):
        resolve_fmr_structures({"CPF_FMR_ECONOMIES": value})


def test_fetch_reads_the_variables_at_call_time(monkeypatch):
    monkeypatch.setenv("CPF_FMR_INCOME_CLASSIFICATION", "hierarchy/WB/H_WB_INCOME/38.0.0")
    payloads = fetch_reference_payloads(session=_FakeSession())
    assert payloads["income_classification"]["_url"].endswith("/hierarchy/WB/H_WB_INCOME/38.0.0")
    assert payloads["economies"]["_url"].endswith("/" + FMR_STRUCTURES["economies"])


def test_fetch_uses_the_structures_it_is_given(monkeypatch):
    monkeypatch.setenv("CPF_FMR_ECONOMIES", "codelist/WB/CL_REF_ECONOMY/9.9.9")
    given = {**FMR_STRUCTURES, "economies": "codelist/WB/CL_REF_ECONOMY/1.2.0"}
    payloads = fetch_reference_payloads(session=_FakeSession(), structures=given)
    assert payloads["economies"]["_url"].endswith("/codelist/WB/CL_REF_ECONOMY/1.2.0")


def test_fetch_makes_no_request_when_a_variable_is_bad(monkeypatch):
    monkeypatch.setenv("CPF_FMR_INCOME_CLASSIFICATION", "39.0")
    sess = _FakeSession()
    with pytest.raises(ValueError, match="CPF_FMR_INCOME_CLASSIFICATION"):
        fetch_reference_payloads(session=sess)
    assert sess.calls == []


def test_an_http_error_names_the_path_and_the_variable():
    path = FMR_STRUCTURES["regions"]
    with pytest.raises(RuntimeError, match="404") as err:
        fetch_reference_payloads(session=_FakeSession(missing=[path]))
    assert path in str(err.value)
    assert "CPF_FMR_REGIONS" in str(err.value)
