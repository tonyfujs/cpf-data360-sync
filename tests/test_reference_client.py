"""Tests for cpf_sync/reference_client.py using a fake HTTP session (no network)."""

from cpf_sync import reference_client
from cpf_sync.reference_client import (
    FMR_STRUCTURES,
    fetch_reference_payloads,
    fetch_structure,
)


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class _FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {})})
        # Echo the path tail so the test can identify which structure was asked.
        return _Resp({"_url": url, "_format": params.get("format")})


def test_fetch_structure_builds_url_and_requests_fusion_json():
    sess = _FakeSession()
    out = fetch_structure("codelist/WB/CL_REF_ECONOMY/1.0", session=sess)
    assert sess.calls[0]["url"].endswith("/codelist/WB/CL_REF_ECONOMY/1.0")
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
        "economies": "codelist/WB/CL_REF_ECONOMY/1.0",
        "regions": "codelist/WB/CL_REF_REGION/2.0",
        "income_groups": "codelist/WB/CL_REF_INCOME_LEVEL/1.0",
        "region_classification": "hierarchy/WB/H_WB_REGIONS/2.1",
        "income_classification": "hierarchy/WB/H_WB_INCOME/2.0",
    }
