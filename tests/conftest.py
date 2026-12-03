"""Shared fixtures: the fixture selection checkout and its parsed theme files."""

from pathlib import Path
from types import SimpleNamespace

import pins
import pytest
from pins.boards import BoardRsConnect

from cpf_sync.selection import load_selection, load_theme_doc

SELECTION_DIR = Path(__file__).parent / "fixtures" / "selection"


@pytest.fixture
def selection():
    return load_selection(selection_dir=SELECTION_DIR)


@pytest.fixture
def theme_docs(selection):
    """Theme id -> parsed (not yet validated) theme document."""
    return {t["id"]: load_theme_doc(selection, t) for t in selection.themes}


class FakeConnectBoard(BoardRsConnect):
    """
    A Posit Connect board that never touches the network: it has a fixed
    ``user_name`` and keeps written pins in a dict. ``isinstance(board,
    BoardRsConnect)`` holds, which is what pin-name qualification checks.
    """

    def __init__(self, user_name: str = "sync_owner"):
        self.user_name = user_name   # shadows the cached property that calls the API
        self.pins: dict[str, object] = {}
        self.writes: dict[str, int] = {}

    def pin_write(self, x, name, type=None, **kwargs):
        """Store ``x``; like pins, return the written version (``v1``, ``v2``, ... per name)."""
        self.pins[name] = x
        self.writes[name] = self.writes.get(name, 0) + 1
        return SimpleNamespace(version=SimpleNamespace(version=f"v{self.writes[name]}"))

    def pin_exists(self, name):
        return name in self.pins

    def pin_read(self, name):
        return self.pins[name]


@pytest.fixture
def connect_board():
    return FakeConnectBoard()


@pytest.fixture
def folder_board(tmp_path):
    folder = tmp_path / "pins"
    folder.mkdir()
    return pins.board_folder(folder)
