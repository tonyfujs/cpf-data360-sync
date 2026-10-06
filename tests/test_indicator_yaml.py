"""Tests for cpf_sync/indicator_yaml.py — parsing one theme file."""

import copy

import pytest

from cpf_sync.indicator_yaml import IndicatorSelection, norm_sector, parse_theme


@pytest.fixture
def planet(selection, theme_docs):
    return parse_theme(theme_docs["planet"], "planet", selection.theme_schema)


@pytest.fixture
def infrastructure(selection, theme_docs):
    return parse_theme(theme_docs["infrastructure"], "infrastructure", selection.theme_schema)


def _parse(doc, selection):
    return parse_theme(doc, "planet", selection.theme_schema)


# ── happy path ────────────────────────────────────────────────────────────

def test_returns_indicator_selection(planet):
    assert isinstance(planet, IndicatorSelection)


def test_selection_is_list_order(planet):
    assert planet.selection == [
        "cereal_yield", "food_price_inflation", "consecutive_dry_days",
        "total_ghg_emissions", "safely_managed_drinking_water",
    ]


def test_sector_names_come_from_the_file(planet, infrastructure):
    assert [r["sector"] for r in planet.records] == [
        "Agriculture", "Agriculture", "Climate change", "Climate change", "Water",
    ]
    # Written as-is: no title-casing, so acronyms such as "ICT" survive.
    assert infrastructure.metadata["internet_users"]["sector"] == "ICT and digital"


def test_metadata_shape_carries_sector_mean(planet):
    assert planet.metadata["cereal_yield"] == {
        "direction": "higher_is_better",
        "sector": "Agriculture",
        "full_name": "Cereal yield (kg per hectare)",
        "sub_category": "Production",
        "label": "Cereal yield",
        "sector_mean": True,
        "most_recent": False,
    }


def test_sector_mean_defaults_to_true_and_false_is_kept(planet):
    flags = {s: m["sector_mean"] for s, m in planet.metadata.items()}
    assert flags == {
        "cereal_yield": True, "food_price_inflation": True, "consecutive_dry_days": True,
        "total_ghg_emissions": False, "safely_managed_drinking_water": True,
    }


def test_fetch_specs_carry_dataset_and_indicator_ids(planet):
    assert planet.fetch_specs[0] == {
        "short_name": "cereal_yield",
        "dataset_id": "WB_WDI",
        "indicator_id": "WB_WDI_AG_YLD_CREL_KG",
        "dimensions": {},
        "most_recent": False,
    }
    assert [s["short_name"] for s in planet.fetch_specs] == planet.selection


def test_dimensions_and_most_recent_reach_fetch_specs_and_metadata(selection, theme_docs):
    doc = copy.deepcopy(theme_docs["planet"])
    entry = doc["sectors"][0]["indicators"][1]
    assert entry["short_name"] == "food_price_inflation"
    entry["dimensions"] = {"UNIT_MEASURE": "PT_GDP", "COMP_BREAKDOWN_1": "_T"}
    entry["most_recent"] = True
    sel = _parse(doc, selection)
    assert sel.fetch_specs[1]["dimensions"] == {"UNIT_MEASURE": "PT_GDP", "COMP_BREAKDOWN_1": "_T"}
    assert sel.fetch_specs[1]["most_recent"] is True
    # cpf-api reads most_recent from the metadata pin; dimensions stay in the sync.
    assert sel.metadata["food_price_inflation"]["most_recent"] is True
    assert "dimensions" not in sel.metadata["food_price_inflation"]


def test_records_keep_the_indicators_endpoint_keys(planet):
    # /indicators serves these verbatim; sector_mean stays out of them.
    assert set(planet.records[0]) == {
        "short_name", "indicator_id", "full_name", "sector",
        "direction", "sub_category", "label",
    }
    assert [r["indicator_id"] for r in planet.records] == [
        "WB_WDI_AG_YLD_CREL_KG", "FAO_CP_23014", "WB_CCKP_CDD",
        "OWID_CB_TOTAL_GHG", "WB_WDI_SH_H2O_SMDW_ZS",
    ]


def test_same_short_name_in_two_themes_parses_independently(planet, infrastructure):
    short = "safely_managed_drinking_water"
    assert short in planet.selection and short in infrastructure.selection
    assert planet.metadata[short]["label"] == "Safely managed drinking water services"
    assert infrastructure.metadata[short]["label"] == "Safe drinking water"


@pytest.mark.parametrize("raw,expected", [
    ("Climate change", "climate change"),
    ("Climate_Change", "climate change"),
    ("  climate   CHANGE ", "climate change"),
    ("ICT and digital", "ict and digital"),
])
def test_norm_sector(raw, expected):
    assert norm_sector(raw) == expected


# ── schema errors ─────────────────────────────────────────────────────────

def test_missing_required_field_raises(selection, theme_docs):
    bad = copy.deepcopy(theme_docs["planet"])
    del bad["sectors"][0]["indicators"][0]["direction"]
    with pytest.raises(ValueError, match="theme 'planet'.*'direction' is a required property"):
        _parse(bad, selection)


def test_invalid_direction_raises(selection, theme_docs):
    bad = copy.deepcopy(theme_docs["planet"])
    bad["sectors"][0]["indicators"][0]["direction"] = "sideways"
    with pytest.raises(ValueError, match="sectors/0/indicators/0/direction"):
        _parse(bad, selection)


def test_unknown_field_raises(selection, theme_docs):
    bad = copy.deepcopy(theme_docs["planet"])
    bad["sectors"][0]["indicators"][0]["unit"] = "kg"
    with pytest.raises(ValueError, match="Additional properties are not allowed"):
        _parse(bad, selection)


def test_unknown_dimension_raises(selection, theme_docs):
    bad = copy.deepcopy(theme_docs["planet"])
    bad["sectors"][0]["indicators"][0]["dimensions"] = {"UNIT": "PT_GDP"}
    with pytest.raises(ValueError, match="Additional properties are not allowed"):
        _parse(bad, selection)


def test_non_boolean_sector_mean_raises(selection, theme_docs):
    bad = copy.deepcopy(theme_docs["planet"])
    bad["sectors"][0]["indicators"][0]["sector_mean"] = "no"
    with pytest.raises(ValueError, match="sector_mean"):
        _parse(bad, selection)


def test_empty_sector_raises(selection, theme_docs):
    bad = copy.deepcopy(theme_docs["planet"])
    bad["sectors"][0]["indicators"] = []
    with pytest.raises(ValueError, match="sectors/0/indicators"):
        _parse(bad, selection)


def test_empty_theme_raises(selection):
    with pytest.raises(ValueError, match="theme 'planet' does not match its schema"):
        _parse({"sectors": []}, selection)


# ── cross-file rules ──────────────────────────────────────────────────────

def test_duplicate_short_name_raises(selection, theme_docs):
    bad = copy.deepcopy(theme_docs["planet"])
    bad["sectors"][1]["indicators"].append(copy.deepcopy(bad["sectors"][0]["indicators"][0]))
    with pytest.raises(ValueError, match="duplicate short_name 'cereal_yield'"):
        _parse(bad, selection)


def test_sector_names_equal_after_normalisation_raise(selection, theme_docs):
    bad = copy.deepcopy(theme_docs["planet"])
    bad["sectors"][2]["name"] = "climate_Change"
    with pytest.raises(ValueError, match="duplicate sector 'climate_Change'"):
        _parse(bad, selection)
