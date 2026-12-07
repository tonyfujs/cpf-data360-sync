"""Tests for cpf_sync/pin_store.py — pin names and the per-theme / shared / index writes."""

import importlib

import pandas as pd
import pytest

from cpf_sync import pin_store
from cpf_sync.pin_store import (
    REF_PIN,
    THEMES_PIN,
    qualify_pin_name,
    read_index,
    resolve_pin_prefix,
    write_index,
    write_reference,
    write_theme,
)


def _obs():
    return pd.DataFrame({"indicator_short": ["a"], "country_code": ["PER"],
                         "year": [2020], "value": [1.0]})


def test_default_shared_pin_names():
    assert REF_PIN == "cpf_country_reference"
    assert THEMES_PIN == "cpf_themes"


def test_folder_board_names_stay_bare(folder_board):
    assert qualify_pin_name(folder_board, "cpf_themes") == "cpf_themes"


def test_connect_board_qualifies_bare_names_with_its_own_account(connect_board):
    assert qualify_pin_name(connect_board, "cpf_themes") == "sync_owner/cpf_themes"


def test_connect_board_keeps_names_that_already_have_an_owner(connect_board):
    assert qualify_pin_name(connect_board, "someone/cpf_themes") == "someone/cpf_themes"


def test_write_theme_on_a_folder_board(folder_board):
    names = write_theme(folder_board, "planet", _obs(), {"theme": "planet"})
    assert names == ("cpf_observations_planet", "cpf_metadata_planet")
    assert folder_board.pin_read("cpf_observations_planet").equals(_obs())
    assert folder_board.pin_read("cpf_metadata_planet") == {"theme": "planet"}


def test_write_theme_on_connect_returns_qualified_names(connect_board):
    names = write_theme(connect_board, "infrastructure", _obs(), {"theme": "infrastructure"})
    assert names == ("sync_owner/cpf_observations_infrastructure",
                     "sync_owner/cpf_metadata_infrastructure")
    assert set(connect_board.pins) == set(names)


def test_write_reference_returns_the_name_written(folder_board, connect_board):
    ref = pd.DataFrame({"country_code": ["PER"]})
    assert write_reference(folder_board, ref) == "cpf_country_reference"
    assert write_reference(connect_board, ref) == "sync_owner/cpf_country_reference"
    assert folder_board.pin_read("cpf_country_reference").equals(ref)


def test_index_round_trip(folder_board):
    index = {"schema_version": 1, "themes": []}
    assert write_index(folder_board, index) == "cpf_themes"
    assert read_index(folder_board) == index


def test_read_index_is_none_before_the_first_run(folder_board, connect_board):
    assert read_index(folder_board) is None
    assert read_index(connect_board) is None


def test_index_on_connect_is_read_back_by_its_qualified_name(connect_board):
    write_index(connect_board, {"schema_version": 1, "themes": []})
    assert set(connect_board.pins) == {"sync_owner/cpf_themes"}
    assert read_index(connect_board) == {"schema_version": 1, "themes": []}


# ── CPF_PIN_PREFIX (the DEV chain) ────────────────────────────────────────

@pytest.fixture
def pin_env(monkeypatch):
    """Reload pin_store under the given pin-name env vars; restores it afterwards."""
    def reload(**env):
        for var in ("CPF_PIN_PREFIX", "CPF_PIN_THEMES", "CPF_PIN_REFERENCE"):
            monkeypatch.delenv(var, raising=False)
        for var, value in env.items():
            monkeypatch.setenv(var, value)
        return importlib.reload(pin_store)

    yield reload
    monkeypatch.undo()
    importlib.reload(pin_store)


def test_no_prefix_keeps_todays_names(pin_env, folder_board):
    store = pin_env()
    assert (store.PIN_PREFIX, store.THEMES_PIN, store.REF_PIN) == (
        "", "cpf_themes", "cpf_country_reference")
    assert store.write_theme(folder_board, "planet", _obs(), {}) == (
        "cpf_observations_planet", "cpf_metadata_planet")


def test_prefix_comes_before_owner_qualification(pin_env, connect_board):
    store = pin_env(CPF_PIN_PREFIX="dev_")
    assert store.write_index(connect_board, {"themes": []}) == "sync_owner/dev_cpf_themes"
    assert store.write_reference(connect_board, pd.DataFrame()) == (
        "sync_owner/dev_cpf_country_reference")
    assert store.write_theme(connect_board, "planet", _obs(), {}) == (
        "sync_owner/dev_cpf_observations_planet", "sync_owner/dev_cpf_metadata_planet")
    assert store.read_index(connect_board) == {"themes": []}


def test_prefix_on_a_folder_board(pin_env, folder_board):
    store = pin_env(CPF_PIN_PREFIX="dev_")
    assert store.write_theme(folder_board, "planet", _obs(), {}) == (
        "dev_cpf_observations_planet", "dev_cpf_metadata_planet")
    assert store.write_index(folder_board, {"themes": []}) == "dev_cpf_themes"
    assert sorted(folder_board.pin_list()) == [
        "dev_cpf_metadata_planet", "dev_cpf_observations_planet", "dev_cpf_themes"]


def test_explicit_shared_names_are_not_prefixed(pin_env):
    store = pin_env(CPF_PIN_PREFIX="dev_", CPF_PIN_THEMES="someone/cpf_themes_trial",
                    CPF_PIN_REFERENCE="cpf_country_reference")
    assert store.THEMES_PIN == "someone/cpf_themes_trial"
    assert store.REF_PIN == "cpf_country_reference"


@pytest.mark.parametrize("bad", ["DEV_", "dev-", "dev/"])
def test_bad_prefix_is_rejected(bad):
    with pytest.raises(ValueError, match=r"CPF_PIN_PREFIX must match \^\[a-z0-9_\]\*\$"):
        resolve_pin_prefix(bad)
