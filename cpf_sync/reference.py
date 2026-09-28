"""
reference.py
============
Layer 1 – country reference loader + classification helper.

Trimmed slice of cpf-api ``src/data_inputs.py`` carrying only what the refresh
pipeline needs:

  * the SDMX FMR reference parsing (regions / income groups / hierarchies),
  * ``load_country_reference`` — merge the five FMR structures into a table,
  * ``_attach_classification_codes`` — attach region/income codes to observations.

Left behind in cpf-api (API-only, not needed here): the ``configure()`` region/
income abbreviation globals, ``payloads_from_dir`` (offline/test fixture loader),
and ``load_aggregation_exclusions``.

The FMR payloads are passed in (fetched live by ``reference_client`` at refresh
time), keyed ``economies / regions / income_groups / region_classification /
income_classification``.
"""
from __future__ import annotations

import pandas as pd


# ---------------------------------------------------------------------------
# SDMX FMR parsing (Fusion-JSON)
# ---------------------------------------------------------------------------

def _parse_codelist_items(payload: dict) -> pd.DataFrame:
    """
    Generic SDMX Codelist parser.

    Walks payload["Codelist"][0]["items"] and extracts each item's id and
    its English name (from names[*] where locale == "en").

    Returns a DataFrame with columns: id, name.
    """
    items = payload["Codelist"][0]["items"]
    rows = []
    for item in items:
        en_name = next(
            (n["value"] for n in item.get("names", []) if n.get("locale") == "en"),
            None,
        )
        rows.append({"id": item["id"], "name": en_name})
    return pd.DataFrame(rows, columns=["id", "name"])


def _parse_hierarchy_pairs(payload: dict, root: str | None = None) -> pd.DataFrame:
    """
    Generic SDMX Hierarchy parser.

    Yields (parent_code, child_code) pairs from a WB SDMX Hierarchy payload.

    If `root` is given, the function first descends into the matching root
    node (e.g. "WLD") and treats its children as the parent codes — used for
    the region hierarchy where countries sit two levels below the top.

    If `root` is None, the top-level codes are treated as parents and their
    immediate children as child codes — used for the income hierarchy where
    countries sit one level below the top.

    Returns a DataFrame with columns: parent_code, child_code.
    """
    top_codes = payload["Hierarchy"][0]["codes"]

    if root is not None:
        root_node = next(c for c in top_codes if c["id"] == root)
        parents = root_node.get("codes", [])
    else:
        parents = top_codes

    rows = []
    for parent in parents:
        for child in parent.get("codes", []):
            rows.append({"parent_code": parent["id"], "child_code": child["id"]})

    return pd.DataFrame(rows, columns=["parent_code", "child_code"])


def _derive_top_level_region_codes(region_class_pairs: pd.DataFrame) -> set[str]:
    """
    A region is "top-level" iff no other region's country set is a strict
    superset of its own.

    For the WB region hierarchy this yields {EAS, ECS, LCN, MEA, NAC, SAS, SSF}
    automatically — AFE and AFW are strict subsets of SSF, all other regions
    are pairwise disjoint.
    """
    by_region = region_class_pairs.groupby("region_code")["country_code"].apply(set)
    top_level = set()
    for code, countries in by_region.items():
        is_subsumed = any(
            other_code != code and countries < other_countries
            for other_code, other_countries in by_region.items()
        )
        if not is_subsumed:
            top_level.add(code)
    return top_level


def _parse_economies(payload: dict) -> pd.DataFrame:
    """country_code, country_name from CL_REF_ECONOMY."""
    df = _parse_codelist_items(payload)
    return df.rename(columns={"id": "country_code", "name": "country_name"})


def _parse_regions(payload: dict) -> pd.DataFrame:
    """region_code, region from CL_AREA."""
    df = _parse_codelist_items(payload)
    return df.rename(columns={"id": "region_code", "name": "region"})


def _parse_income_groups(payload: dict) -> pd.DataFrame:
    """income_group_code, income_group from CL_REF_INCOME_LEVEL."""
    df = _parse_codelist_items(payload)
    return df.rename(columns={"id": "income_group_code", "name": "income_group"})


def _parse_region_classification(payload: dict) -> pd.DataFrame:
    """
    country_code, region_code from H_WB_REGIONS.

    Filtered to top-level regions only — sub-regions like AFE/AFW are
    dropped so each country appears under exactly one region.
    """
    pairs = _parse_hierarchy_pairs(payload, root="WLD")
    pairs = pairs.rename(columns={"parent_code": "region_code", "child_code": "country_code"})
    top_level = _derive_top_level_region_codes(pairs)
    return (
        pairs[pairs["region_code"].isin(top_level)]
        [["country_code", "region_code"]]
        .reset_index(drop=True)
    )


def _parse_income_classification(payload: dict) -> pd.DataFrame:
    """country_code, income_group_code from H_WB_INCOME."""
    pairs = _parse_hierarchy_pairs(payload)
    return (
        pairs.rename(columns={"parent_code": "income_group_code", "child_code": "country_code"})
        [["country_code", "income_group_code"]]
        .reset_index(drop=True)
    )


def load_country_reference(payloads: dict[str, dict]) -> pd.DataFrame:
    """
    Build the country classification table by merging the five FMR structures.

    ``payloads`` is a dict keyed ``economies / regions / income_groups /
    region_classification / income_classification`` (see
    ``reference_client.fetch_reference_payloads``).

    Returns a DataFrame with columns:
        country_code, country_name,
        region_code, region,
        income_group_code, income_group

    Only countries classified into both a top-level region and an income group
    appear. Sub-regions (AFE, AFW) are excluded so each country maps to one region.

    Raises ``ValueError`` if a region has no English name in the region codelist,
    so the refresh fails before publishing a reference cpf-api cannot serve.
    """
    economies = _parse_economies(payloads["economies"])
    regions = _parse_regions(payloads["regions"])
    region_class = _parse_region_classification(payloads["region_classification"])
    income_groups = _parse_income_groups(payloads["income_groups"])
    income_class = _parse_income_classification(payloads["income_classification"])

    df = (
        economies
        .merge(region_class, on="country_code", how="inner")
        .merge(regions, on="region_code", how="left")
        .merge(income_class, on="country_code", how="inner")
        .merge(income_groups, on="income_group_code", how="left")
    )
    unnamed = sorted(df.loc[df["region"].isna(), "region_code"].unique())
    if unnamed:
        raise ValueError(
            f"No English name in the FMR region codelist for region(s): {', '.join(unnamed)}"
        )
    return df[
        ["country_code", "country_name",
         "region_code", "region",
         "income_group_code", "income_group"]
    ].reset_index(drop=True)


def _attach_classification_codes(data: pd.DataFrame, ref: pd.DataFrame) -> pd.DataFrame:
    """
    Attach region_code / income_group_code from ref on country_code.

    Drops legacy name columns (region, income_group) if present on input.
    Rows whose country_code is absent from ref receive NaN codes and are
    preserved — this is deliberate so global calculations still see them,
    while peer-group filters naturally exclude them.
    """
    df = data.drop(columns=["region", "income_group"], errors="ignore")
    return df.merge(
        ref[["country_code", "region_code", "income_group_code"]],
        on="country_code",
        how="left",
    )
