"""Tests for cpf_sync/indicator_yaml.py — the enriched-YAML loader."""

import copy
from pathlib import Path

import pytest

from cpf_sync.indicator_yaml import (
    SECTOR_KEY_MAP,
    IndicatorSelection,
    load_enriched_yaml,
    parse_indicator_selection,
)

FIXTURE = Path(__file__).parent / "fixtures" / "enriched_planet.yaml"

# NB: cpf-api's smoke test against a committed repo-root indicator-selection.yaml
# is intentionally omitted here — this repo fetches the enriched YAML from GitHub
# at run time and carries no committed copy. The offline fixture below is the
# unit-test surface.


@pytest.fixture
def doc():
    return load_enriched_yaml(FIXTURE)


@pytest.fixture
def sel(doc):
    return parse_indicator_selection(doc, pillar="planet")


# ── happy path ────────────────────────────────────────────────────────────

def test_returns_indicator_selection(sel):
    assert isinstance(sel, IndicatorSelection)


def test_selection_is_document_order(sel):
    assert sel.selection == [
        "cereal_yield", "food_price_inflation", "consecutive_dry_days",
    ]


def test_metadata_shape_matches_build_indicator_metadata(sel):
    meta = sel.metadata["cereal_yield"]
    assert meta == {
        "direction": "higher_is_better",
        "sector": "Agriculture",
        "full_name": "Cereal yield (kg per hectare)",
        "sub_category": "Production",
        "label": "Cereal yield",
    }


def test_group_becomes_sub_category(sel):
    assert sel.metadata["food_price_inflation"]["sub_category"] == "Food and Nutrition"


def test_climate_change_key_maps_to_climate_change_sector(sel):
    # Lower-case "change" — must match existing sector strings in the codebase.
    assert sel.metadata["consecutive_dry_days"]["sector"] == "Climate change"
    assert SECTOR_KEY_MAP["climate_change"] == "Climate change"


def test_fetch_specs_carry_dataset_and_indicator_ids(sel):
    assert sel.fetch_specs[0] == {
        "short_name": "cereal_yield",
        "dataset_id": "WB_WDI",
        "indicator_id": "WB_WDI_AG_YLD_CREL_KG",
    }
    assert {s["short_name"] for s in sel.fetch_specs} == set(sel.selection)


def test_records_have_indicator_endpoint_keys(sel):
    rec = sel.records[0]
    assert set(rec) == {
        "short_name", "indicator_id", "full_name", "sector",
        "direction", "sub_category", "label",
    }
    assert len(sel.records) == 3


def test_records_carry_the_data360_indicator_id(sel):
    # Serves /indicators, which the report uses to link each indicator to its
    # Data360 page. Value-checked so wiring dataset_id here would be caught.
    assert sel.records[0]["indicator_id"] == "WB_WDI_AG_YLD_CREL_KG"
    assert [r["indicator_id"] for r in sel.records] == [
        "WB_WDI_AG_YLD_CREL_KG", "FAO_CP_23014", "WB_CCKP_CDD",
    ]


# ── error cases ───────────────────────────────────────────────────────────

def test_missing_pillar_raises(doc):
    with pytest.raises(ValueError, match="pillar 'people' not found"):
        parse_indicator_selection(doc, pillar="people")


def test_unknown_sector_key_raises(doc):
    bad = copy.deepcopy(doc)
    bad["planet"]["not_a_sector"] = bad["planet"].pop("agriculture")
    with pytest.raises(ValueError, match="unknown sector key"):
        parse_indicator_selection(bad)


def test_missing_required_key_raises(doc):
    bad = copy.deepcopy(doc)
    del bad["planet"]["agriculture"][0]["direction"]
    with pytest.raises(ValueError, match="missing keys.*direction"):
        parse_indicator_selection(bad)


def test_invalid_direction_raises(doc):
    bad = copy.deepcopy(doc)
    bad["planet"]["agriculture"][0]["direction"] = "sideways"
    with pytest.raises(ValueError, match="invalid direction"):
        parse_indicator_selection(bad)


def test_duplicate_short_name_raises(doc):
    bad = copy.deepcopy(doc)
    dup = copy.deepcopy(bad["planet"]["agriculture"][0])
    bad["planet"]["climate_change"].append(dup)
    with pytest.raises(ValueError, match="duplicate short_name 'cereal_yield'"):
        parse_indicator_selection(bad)


def test_empty_pillar_raises():
    with pytest.raises(ValueError, match="no indicators"):
        parse_indicator_selection({"planet": {}})
