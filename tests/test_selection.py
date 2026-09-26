"""Tests for cpf_sync/selection.py — loading themes.yaml, theme files and schemas."""

import shutil
from pathlib import Path

import pytest
import yaml

from cpf_sync.selection import RAW_BASE_URL, load_selection, load_theme_doc, raw_base_url

SELECTION_DIR = Path(__file__).parent / "fixtures" / "selection"


class FakeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    """Serves the fixture selection folder as if it were the raw GitHub URL."""

    def __init__(self, root=SELECTION_DIR, base_url=RAW_BASE_URL):
        self.root, self.base_url, self.urls = Path(root), base_url, []

    def get(self, url, timeout=None):
        self.urls.append(url)
        path = self.root / url[len(self.base_url):]
        if not path.is_file():
            return FakeResponse("Not Found", status_code=404)
        return FakeResponse(path.read_text(encoding="utf-8"))


@pytest.fixture
def selection_copy(tmp_path):
    dest = tmp_path / "selection"
    shutil.copytree(SELECTION_DIR, dest)
    return dest


def _edit_index(root, edit):
    path = root / "themes.yaml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(doc)
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def test_local_checkout_lists_themes_in_index_order():
    sel = load_selection(selection_dir=SELECTION_DIR)
    assert [t["id"] for t in sel.themes] == ["planet", "infrastructure"]
    assert sel.themes[1] == {
        "id": "infrastructure", "name": "Infrastructure", "file": "themes/infrastructure.yaml",
    }


def test_theme_schema_is_loaded_with_the_index():
    sel = load_selection(selection_dir=SELECTION_DIR)
    assert sel.theme_schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert sel.theme_schema["required"] == ["sectors"]


def test_load_theme_doc_reads_the_listed_file():
    sel = load_selection(selection_dir=SELECTION_DIR)
    doc = load_theme_doc(sel, sel.themes[1])
    assert [s["name"] for s in doc["sectors"]] == ["Energy", "Water", "ICT and digital"]


def test_raw_url_is_used_when_no_local_checkout():
    session = FakeSession()
    sel = load_selection(session=session)
    load_theme_doc(sel, sel.themes[0])
    assert session.urls == [
        RAW_BASE_URL + "themes.yaml",
        RAW_BASE_URL + "schema/themes-index.schema.json",
        RAW_BASE_URL + "schema/theme.schema.json",
        RAW_BASE_URL + "themes/planet.yaml",
    ]


def test_raw_base_url_points_at_main():
    assert RAW_BASE_URL == (
        "https://raw.githubusercontent.com/WB-DECIS/cpf-indicator-selection/main/"
    )


def test_raw_base_url_follows_the_ref():
    assert raw_base_url() == RAW_BASE_URL
    assert raw_base_url("DEV") == (
        "https://raw.githubusercontent.com/WB-DECIS/cpf-indicator-selection/DEV/"
    )


@pytest.mark.parametrize("ref", ["main", "DEV"])
def test_ref_selects_the_branch_read(ref):
    session = FakeSession(base_url=raw_base_url(ref))
    sel = load_selection(session=session, ref=ref)
    load_theme_doc(sel, sel.themes[0])
    assert len(session.urls) == 4
    assert all(url.startswith(raw_base_url(ref)) for url in session.urls)


def test_local_checkout_wins_over_the_ref():
    session = FakeSession(base_url=raw_base_url("DEV"))
    sel = load_selection(selection_dir=SELECTION_DIR, session=session, ref="DEV")
    load_theme_doc(sel, sel.themes[0])
    assert [t["id"] for t in sel.themes] == ["planet", "infrastructure"]
    assert session.urls == []


def test_http_error_propagates(tmp_path):
    with pytest.raises(RuntimeError, match="HTTP 404"):
        load_selection(session=FakeSession(root=tmp_path))


def test_duplicate_theme_id_raises(selection_copy):
    _edit_index(selection_copy, lambda d: d["themes"].append(dict(d["themes"][0])))
    with pytest.raises(ValueError, match="duplicate theme id 'planet'"):
        load_selection(selection_dir=selection_copy)


def test_index_failing_the_schema_raises(selection_copy):
    _edit_index(selection_copy, lambda d: d["themes"][0].update(id="Planet"))
    with pytest.raises(ValueError, match="themes.yaml.*does not match"):
        load_selection(selection_dir=selection_copy)


def test_missing_theme_file_fails_only_when_read(selection_copy):
    (selection_copy / "themes" / "infrastructure.yaml").unlink()
    sel = load_selection(selection_dir=selection_copy)   # the index itself is fine
    with pytest.raises(FileNotFoundError):
        load_theme_doc(sel, sel.themes[1])
