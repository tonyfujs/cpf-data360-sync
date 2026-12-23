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

Which artefact each structure comes from is configurable: ``FMR_STRUCTURES``
holds the defaults, and a ``CPF_FMR_*`` environment variable replaces one of them
(``resolve_fmr_structures``), so a new version needs no code change.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping

FMR_BASE = "https://fmr.worldbank.org/FMR/ws/public/sdmxapi/rest"

# logical name -> default SDMX REST path (structure-type/agency/id/version).
# Keys match the argument names of reference.load_country_reference(payloads).
#
# The FMR renumbered its codelists to three-part versions (1.0 is now 1.0.0), but
# not these two hierarchies: check that a version exists, and what it holds,
# before changing it. H_WB_INCOME 2.0.0 is NOT 2.0: it is a historical list (165
# countries, China as low income) that loads without an error.
#
# Region names come from CL_AREA 2.0.0, the version every code in H_WB_REGIONS 2.1
# points to (CL_REF_REGION dropped SSF). Change the two together: a CL_AREA
# version without a region the hierarchy uses fails the refresh.
FMR_STRUCTURES = {
    "economies": "codelist/WB/CL_REF_ECONOMY/1.0.0",
    "regions": "codelist/WB/CL_AREA/2.0.0",
    "income_groups": "codelist/WB/CL_REF_INCOME_LEVEL/1.0.0",
    "region_classification": "hierarchy/WB/H_WB_REGIONS/2.1",
    "income_classification": "hierarchy/WB/H_WB_INCOME/2.0",
}

# agency/id/version, with one exact version: x.y or x.y.z, plus an optional
# "-extension". Wildcards ("~", "latest", "all") do not match: with "~", a new
# CL_AREA version broke the refresh without any change here.
_ARTEFACT = re.compile(
    r"[A-Za-z][A-Za-z0-9_.-]*/[A-Za-z0-9_@$-]+/[0-9]+\.[0-9]+(\.[0-9]+)?(-[A-Za-z0-9.-]+)?"
)


def fmr_variable(name: str) -> str:
    """The environment variable that replaces the default path of structure ``name``."""
    return f"CPF_FMR_{name.upper()}"


def resolve_fmr_structures(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """
    The FMR path of each structure: its ``CPF_FMR_*`` variable in ``env`` (default:
    the process environment), or the ``FMR_STRUCTURES`` default when unset/blank.

    A value that is not ``type/agency/id/version``, has another structure type
    than the default, or does not name one exact version raises ``ValueError``.
    """
    env = os.environ if env is None else env
    paths = {}
    for name, default in FMR_STRUCTURES.items():
        path = (env.get(fmr_variable(name)) or "").strip() or default
        expected_type = default.partition("/")[0]
        structure_type, _, artefact = path.partition("/")
        if structure_type != expected_type or not _ARTEFACT.fullmatch(artefact):
            raise ValueError(
                f"{fmr_variable(name)} must be {expected_type}/<agency>/<id>/<version> with "
                f"one exact version, for example {default}; got {path!r}"
            )
        paths[name] = path
    return paths


def fetch_structure(path: str, session=None, base_url: str = FMR_BASE, timeout: int = 120) -> dict:
    """Fetch one FMR structure as Fusion-JSON."""
    import requests

    sess = session or requests.Session()
    resp = sess.get(f"{base_url}/{path}", params={"format": "fusion-json"}, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def fetch_reference_payloads(session=None,
                             structures: Mapping[str, str] | None = None) -> dict[str, dict]:
    """
    Fetch all five FMR structures, from ``structures`` (``{logical_name: path}``)
    or, when not given, from the paths ``resolve_fmr_structures`` returns.

    Returns ``{logical_name: fusion_json_payload}`` keyed exactly as
    ``reference.load_country_reference`` expects. An HTTP error raises
    ``RuntimeError`` naming the path and the variable that replaces it.
    """
    import requests

    structures = resolve_fmr_structures() if structures is None else structures
    sess = session or requests.Session()
    payloads = {}
    for name, path in structures.items():
        try:
            payloads[name] = fetch_structure(path, sess)
        except requests.HTTPError as err:
            raise RuntimeError(
                f"The FMR did not return {path} ({err}). If this artefact was renumbered "
                f"or moved, set {fmr_variable(name)} to its new path."
            ) from err
    return payloads
