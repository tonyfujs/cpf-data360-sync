"""Shared fixtures: the fixture selection checkout and its parsed theme files."""

from pathlib import Path

import pytest

from cpf_sync.selection import load_selection, load_theme_doc

SELECTION_DIR = Path(__file__).parent / "fixtures" / "selection"


@pytest.fixture
def selection():
    return load_selection(selection_dir=SELECTION_DIR)


@pytest.fixture
def theme_docs(selection):
    """Theme id -> parsed (not yet validated) theme document."""
    return {t["id"]: load_theme_doc(selection, t) for t in selection.themes}
