"""
reference_client.py
===================
Layer 1 – HTTP client for the World Bank SDMX FMR (Fusion Metadata Registry).

Fetches the five structures that build the country classification reference
(economies, regions, income groups, and the region/income hierarchies). These
were previously read from ``inputs/reference/*.json``; the refresh script now
pulls them live so the reference stays current.

The FMR serves SDMX-ML XML by default; ``?format=fusion-json`` returns the
Fusion-JSON shape that ``reference`` already knows how to parse
(``{"meta": ..., "Codelist"|"Hierarchy": [...]}``).
"""
from __future__ import annotations

FMR_BASE = "https://fmr.worldbank.org/FMR/ws/public/sdmxapi/rest"

# logical name -> SDMX REST path (structure-type/agency/id/version).
# Keys match the argument names of reference.load_country_reference(payloads).
# Region names come from CL_AREA 2.0: every code in H_WB_REGIONS 2.1 points to
# WB:CL_AREA(2.0) (CL_REF_REGION dropped SSF). Later CL_AREA versions (2.2,
# 2.2.0) drop the WB region codes EAS, ECS, LCN, MEA, NAC, SAS, AFE and AFW, so
# do not take the latest version. If you change the H_WB_REGIONS version, change
# CL_AREA to the version its code URNs name.
FMR_STRUCTURES = {
    "economies": "codelist/WB/CL_REF_ECONOMY/1.0",
    "regions": "codelist/WB/CL_AREA/2.0",
    "income_groups": "codelist/WB/CL_REF_INCOME_LEVEL/1.0",
    "region_classification": "hierarchy/WB/H_WB_REGIONS/2.1",
    "income_classification": "hierarchy/WB/H_WB_INCOME/2.0",
}


def fetch_structure(path: str, session=None, base_url: str = FMR_BASE, timeout: int = 120) -> dict:
    """Fetch one FMR structure as Fusion-JSON."""
    import requests

    sess = session or requests.Session()
    resp = sess.get(f"{base_url}/{path}", params={"format": "fusion-json"}, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def fetch_reference_payloads(session=None) -> dict[str, dict]:
    """
    Fetch all five FMR structures.

    Returns ``{logical_name: fusion_json_payload}`` keyed exactly as
    ``reference.load_country_reference`` expects.
    """
    import requests

    sess = session or requests.Session()
    return {name: fetch_structure(path, sess) for name, path in FMR_STRUCTURES.items()}
