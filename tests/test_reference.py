"""
Tests for cpf_sync/reference.py — FMR/SDMX Fusion-JSON parsing and the country
reference merge.

These mirror the reference-parsing cases in cpf-api's test_data_inputs.py, but
use small synthetic Fusion-JSON payloads (hand-built dicts) instead of recorded
JSON fixtures — keeping this repo lightweight while still catching drift in its
vendored copy of the parsers.
"""

import pandas as pd
import pytest

from cpf_sync.reference import (
    _attach_classification_codes,
    _derive_top_level_region_codes,
    _parse_codelist_items,
    _parse_economies,
    _parse_hierarchy_pairs,
    _parse_income_classification,
    _parse_income_groups,
    _parse_region_classification,
    _parse_regions,
    load_country_reference,
)


def _codelist(items):
    """Fusion-JSON Codelist payload from (id, en_name) pairs."""
    return {
        "Codelist": [
            {"items": [
                {"id": cid, "names": [{"locale": "en", "value": name}]}
                for cid, name in items
            ]}
        ]
    }


@pytest.fixture
def payloads():
    """
    Five synthetic FMR structures, consistent with each other:

      * economies AAA / BBB / CCC
      * regions R1 (top-level) and R2 (a strict subset of R1 → dropped)
      * income groups G1 / G2
      * region hierarchy: WLD → R1 → {AAA, BBB, CCC}; R2 → {BBB}
      * income hierarchy: G1 → {AAA}; G2 → {BBB}   (CCC unclassified)

    So load_country_reference keeps AAA + BBB and inner-joins CCC away (no income).
    """
    return {
        "economies": _codelist([("AAA", "Alphaland"), ("BBB", "Betaland"), ("CCC", "Gammaland")]),
        "regions": _codelist([("R1", "Region One"), ("R2", "Region Two")]),
        "income_groups": _codelist([("G1", "Group One"), ("G2", "Group Two")]),
        "region_classification": {"Hierarchy": [{"codes": [
            {"id": "WLD", "codes": [
                {"id": "R1", "codes": [{"id": "AAA"}, {"id": "BBB"}, {"id": "CCC"}]},
                {"id": "R2", "codes": [{"id": "BBB"}]},
            ]}
        ]}]},
        "income_classification": {"Hierarchy": [{"codes": [
            {"id": "G1", "codes": [{"id": "AAA"}]},
            {"id": "G2", "codes": [{"id": "BBB"}]},
        ]}]},
    }


# ── generic SDMX parsers ────────────────────────────────────────────────────

def test_parse_codelist_items_extracts_id_and_english_name():
    payload = {
        "Codelist": [
            {"items": [
                {"id": "X", "names": [{"locale": "en", "value": "X-name"}]},
                {"id": "Y", "names": [
                    {"locale": "fr", "value": "Y-fr"},
                    {"locale": "en", "value": "Y-name"},
                ]},
            ]}
        ]
    }
    df = _parse_codelist_items(payload)
    assert list(df.columns) == ["id", "name"]
    assert df.iloc[1].to_dict() == {"id": "Y", "name": "Y-name"}


def test_parse_hierarchy_pairs_with_root():
    payload = {"Hierarchy": [{"codes": [
        {"id": "WLD", "codes": [
            {"id": "R1", "codes": [{"id": "AAA"}, {"id": "BBB"}]},
            {"id": "R2", "codes": [{"id": "CCC"}]},
        ]}
    ]}]}
    df = _parse_hierarchy_pairs(payload, root="WLD")
    assert sorted(df.itertuples(index=False, name=None)) == [
        ("R1", "AAA"), ("R1", "BBB"), ("R2", "CCC"),
    ]


def test_parse_hierarchy_pairs_without_root():
    payload = {"Hierarchy": [{"codes": [
        {"id": "G1", "codes": [{"id": "AAA"}]},
        {"id": "G2", "codes": [{"id": "BBB"}, {"id": "CCC"}]},
    ]}]}
    df = _parse_hierarchy_pairs(payload)
    assert sorted(df.itertuples(index=False, name=None)) == [
        ("G1", "AAA"), ("G2", "BBB"), ("G2", "CCC"),
    ]


def test_derive_top_level_region_codes_strict_subset_excluded():
    pairs = pd.DataFrame([
        {"region_code": "R1", "country_code": "AAA"},
        {"region_code": "R1", "country_code": "BBB"},
        {"region_code": "R1", "country_code": "CCC"},
        {"region_code": "R2", "country_code": "BBB"},   # ⊂ R1
        {"region_code": "R3", "country_code": "DDD"},   # disjoint
    ])
    assert _derive_top_level_region_codes(pairs) == {"R1", "R3"}


# ── per-structure parser wrappers ───────────────────────────────────────────

def test_parse_economies(payloads):
    df = _parse_economies(payloads["economies"])
    assert list(df.columns) == ["country_code", "country_name"]
    assert df.set_index("country_code").loc["AAA", "country_name"] == "Alphaland"


def test_parse_regions(payloads):
    df = _parse_regions(payloads["regions"])
    assert list(df.columns) == ["region_code", "region"]
    assert df.set_index("region_code").loc["R1", "region"] == "Region One"


def test_parse_income_groups(payloads):
    df = _parse_income_groups(payloads["income_groups"])
    assert set(df["income_group_code"]) == {"G1", "G2"}


def test_parse_region_classification_filters_to_top_level(payloads):
    df = _parse_region_classification(payloads["region_classification"])
    assert set(df["region_code"].unique()) == {"R1"}     # R2 (⊂ R1) dropped
    assert sorted(df["country_code"]) == ["AAA", "BBB", "CCC"]


def test_parse_income_classification(payloads):
    df = _parse_income_classification(payloads["income_classification"])
    assert df.set_index("country_code").loc["AAA", "income_group_code"] == "G1"


# ── load_country_reference (the merge) ──────────────────────────────────────

def test_load_country_reference_columns_and_inner_join(payloads):
    df = load_country_reference(payloads)
    assert list(df.columns) == [
        "country_code", "country_name",
        "region_code", "region",
        "income_group_code", "income_group",
    ]
    # CCC has no income classification → dropped by the inner join.
    assert set(df["country_code"]) == {"AAA", "BBB"}
    aaa = df.set_index("country_code").loc["AAA"]
    assert aaa["region"] == "Region One"
    assert aaa["income_group"] == "Group One"


@pytest.mark.parametrize("regions", [
    _codelist([("R2", "Region Two")]),                                   # R1 not listed
    {"Codelist": [{"items": [{"id": "R1", "names": [{"locale": "fr", "value": "Région Un"}]}]}]},
])
def test_load_country_reference_raises_on_region_without_name(payloads, regions):
    """A region the API would serve with no name fails the refresh instead."""
    with pytest.raises(ValueError, match="R1"):
        load_country_reference({**payloads, "regions": regions})


# ── _attach_classification_codes ────────────────────────────────────────────

def _make_ref():
    return pd.DataFrame([
        {"country_code": "PER", "country_name": "Peru",
         "region_code": "LCN", "region": "Latin America & Caribbean",
         "income_group_code": "UMC", "income_group": "Upper middle income"},
        {"country_code": "EGY", "country_name": "Egypt",
         "region_code": "MEA", "region": "MENA",
         "income_group_code": "LMC", "income_group": "Lower middle income"},
    ])


def test_attach_codes_merges_known_countries():
    out = _attach_classification_codes(
        pd.DataFrame([
            {"country_code": "PER", "indicator_short": "ind_a", "year": 2020, "value": 1.0},
            {"country_code": "EGY", "indicator_short": "ind_a", "year": 2020, "value": 2.0},
        ]),
        _make_ref(),
    )
    assert list(out["region_code"]) == ["LCN", "MEA"]
    assert list(out["income_group_code"]) == ["UMC", "LMC"]


def test_attach_codes_nan_for_unknown_country():
    out = _attach_classification_codes(
        pd.DataFrame([{"country_code": "ZZZ", "indicator_short": "ind_a", "year": 2020, "value": 1.0}]),
        _make_ref(),
    )
    assert pd.isna(out.iloc[0]["region_code"])


def test_attach_codes_drops_legacy_name_columns():
    out = _attach_classification_codes(
        pd.DataFrame([{"country_code": "PER", "indicator_short": "ind_a", "year": 2020,
                       "value": 1.0, "region": "Old", "income_group": "Old"}]),
        _make_ref(),
    )
    assert "region" not in out.columns and "income_group" not in out.columns
    assert out.iloc[0]["region_code"] == "LCN"
