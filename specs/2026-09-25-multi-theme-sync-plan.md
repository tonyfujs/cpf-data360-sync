# Multi-theme cpf-data360-sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the single-pillar refresh job into one that publishes a dataset per theme. The job reads the theme index and the per-theme lists from `cpf-indicator-selection`, validates each list against that repository's JSON Schema, and writes `cpf_observations_<id>` / `cpf_metadata_<id>` per theme. It then writes the shared `cpf_country_reference` and, last, the `cpf_themes` index, which is what `cpf-api` reads. A theme that fails is not published, and does not stop the others.

**Architecture:** A new `cpf_sync/selection.py` reads `themes.yaml`, the theme files and `schema/*.json` from a local checkout (`CPF_SELECTION_DIR`) or the raw files on the branch `CPF_SELECTION_REF` names (`main` by default, `DEV` for the DEV chain). `indicator_yaml.parse_theme()` turns one validated theme file into today's `IndicatorSelection`, with sector names taken from the file and `sector_mean` added to the metadata. `pipeline.run_theme()` validates, fetches and publishes one theme and returns a `ThemeResult` instead of raising. `pipeline.build_index()` merges this run's results with the previous index. `pin_store` prepends `CPF_PIN_PREFIX` (`dev_` on DEV) to every derived or default pin name, then qualifies it for the board: `owner/name` on Connect, bare on a folder board. The Quarto document loops over the themes, reports one section per theme, writes the reference and then the index, and raises in its last cell if any theme failed.

**Tech Stack:** Python 3.11, pandas, pins-python 0.9.1, jsonschema 4 (new), PyYAML, requests, pytest 8, Quarto (jupyter engine).

**Spec:** [`specs/2026-09-25-multi-theme-design.md`](https://github.com/WB-DECIS/cpf-report/blob/claude/vigilant-mayer-k6q1po/specs/2026-09-25-multi-theme-design.md) in `cpf-report`, section 2 ("Data pipeline — `cpf-data360-sync`"), "Seams and owners" and "Rollout". Read those sections before you start; this plan is written against them.

## Global Constraints

- **Vocabulary:** the concept is **theme** in all new code, pins and settings. "pillar" goes: the metadata pin's `pillar` key becomes `theme`, and `CPF_PILLAR` is removed.
- **Theme ids** match `^[a-z][a-z0-9_]*$` (enforced by the index schema). An id becomes a pin-name suffix here and a Shiny module namespace in the app.
- **Seams implemented** (spec → "Seams and owners"), both owned or consumed here:
  - `| selection → sync | themes.yaml, themes/<id>.yaml (7 fields + optional sector_mean) and their JSON Schema | cpf-indicator-selection (schema, CI) | cpf-data360-sync (validates against the same schema, plus the cross-file rules) | selection CI; sync parser tests |`: this repository is the **consumer**.
  - `| sync → api | cpf_themes index (pin names as written), cpf_observations_<id>, cpf_metadata_<id> (records in list order, sector_mean in indicator_metadata), cpf_country_reference | cpf-data360-sync | cpf-api (reads the index named by CPF_PIN_THEMES) | sync: index contents, record order; API: verbatim names, skipped theme, legacy switch |`: this repository is the **producer**.
  - The "sync → api, on Connect" row (viewer access) is a manual runbook, written into the README in Task 6.
- **Fixed contract values**. Use them verbatim; `cpf-api` and `cpf-indicator-selection` are planned against the same ones:
  - Raw base URL: `https://raw.githubusercontent.com/WB-DECIS/cpf-indicator-selection/<ref>/`, where `<ref>` is `CPF_SELECTION_REF` (default `main`). `CPF_SELECTION_REF` is ignored when `CPF_SELECTION_DIR` is set. Files `themes.yaml`, `themes/<id>.yaml`, `schema/themes-index.schema.json`, `schema/theme.schema.json`.
  - Cross-file rules, checked in code: theme ids unique in `themes.yaml`; every listed file exists (a missing one fails only its own theme); `short_name` unique within a file; sector names unique within a file after `norm(s) = " ".join(s.replace("_", " ").split()).lower()`.
  - Per-theme pins `cpf_observations_<id>` (parquet, today's columns) and `cpf_metadata_<id>` (json, today's keys with `pillar` → `theme`; every `indicator_metadata[short]` carries `sector_mean: bool`, always present, default `true`; `records` in list order).
  - Shared pins: `cpf_country_reference` (name from `CPF_PIN_REFERENCE`), then the index (name from `CPF_PIN_THEMES`, default `cpf_themes`), written **last**:
    `{"schema_version": 1, "generated_at", "reference_pin", "themes": [{"theme_id", "theme_name", "order", "observations_pin", "metadata_pin", "generated_at"}]}`. `order` is the 1-based position in `themes.yaml`. Skipped and failed themes keep their previous entry, with `order` re-numbered. Themes no longer listed are dropped.
  - Pin names follow the board: on `pins.boards.BoardRsConnect` a bare name is written as `f"{board.user_name}/{name}"`, and a name containing `/` is kept. Folder boards use bare names. The index stores names exactly as written.
  - `CPF_PIN_PREFIX` (default empty) is prepended to every derived and default pin name (`cpf_themes`, `cpf_country_reference`, `cpf_observations_<id>`, `cpf_metadata_<id>`) **before** owner qualification. An explicit `CPF_PIN_THEMES` / `CPF_PIN_REFERENCE` value is used as given (no prefix added). The prefix must match `^[a-z0-9_]*$`; anything else raises `ValueError`.
  - A theme is **not** published if its file fails validation, or if any of its sectors ends up with no indicator data.
- **DEV environment** (fixed contract; the other three repositories are planned against the same one). Each of the four repositories has a `DEV` branch and `main`. This job runs as two Connect contents:
  - DEV: Connect content tracking `DEV`; vars `CPF_SELECTION_REF=DEV`, `CPF_PIN_PREFIX=dev_` → writes `dev_cpf_themes`, `dev_cpf_observations_<id>`, `dev_cpf_metadata_<id>`, `dev_cpf_country_reference` (owner-qualified on Connect). `dev-cpf-api` reads them with `CPF_PIN_THEMES=<sync-owner>/dev_cpf_themes`.
  - PROD: content tracking `main`; `CPF_SELECTION_REF` unset (= `main`), no prefix. `cpf-api` reads with `CPF_PIN_THEMES=<sync-owner>/cpf_themes`.
  - The API needs no code change for DEV: pin names come verbatim from the index, and only `CPF_PIN_THEMES` differs. The partial-publish guard is unchanged; DEV runs full renders.
- **Settings.** Removed: `CPF_PILLAR`, `CPF_INDICATOR_YAML`, `CPF_PIN_OBSERVATIONS`, `CPF_PIN_METADATA`, `SECTOR_KEY_MAP`. Added: `CPF_SELECTION_DIR`, `CPF_SELECTION_REF`, `CPF_THEMES`, `CPF_PIN_THEMES`, `CPF_PIN_PREFIX`. Kept: `CPF_PIN_REFERENCE`, `CPF_PINS_BOARD`, `CPF_PINS_FOLDER`, `CPF_TIME_FROM`, `CPF_MAX_INDICATORS`, `CPF_FETCH_PROGRESS_LOG`. `CPF_ALLOW_PARTIAL_PUBLISH=1` is now required for either `CPF_THEMES` or `CPF_MAX_INDICATORS` on `connect`.
- **Schema files:** the two files under `tests/fixtures/selection/schema/` must be byte-identical copies of `schema/*.json` in `cpf-indicator-selection`, as that repository's plan ships them. If its final files differ from the ones below, copy theirs over and re-run the suite; no test depends on the schema's wording.
- **Tests never touch the network.** Data360 and the FMR are faked with `monkeypatch`. Pin round-trips use `pins.board_folder(tmp_path)`. Connect-name qualification uses the `FakeConnectBoard` stub in `tests/conftest.py`, a `BoardRsConnect` subclass that never calls the API.
- **Running:** from the repository root, after `uv pip install -r requirements.txt -r requirements-dev.txt` (`pip` works too): `python -m pytest -q`. The suite has **59** tests before Task 1 and **120** after Task 4.
- **Commits:** conventional prefixes (`feat:`, `fix:`, `test:`, `refactor:`, `docs:`, `chore:`), on branch `claude/vigilant-mayer-k6q1po` (already checked out). Do not push or deploy.
- **Branches:** feature branch from `DEV` → PR into `DEV` (CI green) → Connect redeploys the DEV content → check the DEV chain → PR `DEV` → `main` → the PROD content redeploys. Hotfixes branch from `main`, PR into `main`, then `main` is merged back into `DEV`. This plan's branch is based on `DEV` (create `DEV` from `main` first if it does not exist yet; README → "One-time setup", Task 6) and its PR targets `DEV`. Never deploy PROD before the change is checked on DEV.
- **Scope:** this repository only. The chain diagram mirrored in `README.md` ("Where this fits") is updated in rollout step 6, together with its copies in the other repositories.

## File map

| File | Status | Responsibility |
|---|---|---|
| `cpf_sync/selection.py` | new | Read `themes.yaml`, the theme files and the schemas (local checkout, or the raw URL of the `CPF_SELECTION_REF` branch); validate the index |
| `cpf_sync/indicator_yaml.py` | rewrite | `parse_theme()`, `norm_sector()`; delete `SECTOR_KEY_MAP`, `parse_indicator_selection()`, `RAW_URL`, the enriched-YAML loaders |
| `cpf_sync/pin_store.py` | modify | `CPF_PIN_PREFIX`, `qualify_pin_name()`, `write_theme()`, `write_reference()`, `write_index()`, `read_index()`, `THEMES_PIN`; delete `OBS_PIN` / `META_PIN` / `write_snapshot()` |
| `cpf_sync/pipeline.py` | rewrite | `ThemeResult`, `run_theme()`, `build_index()`, `CPF_THEMES` handling, the partial-publish guard, the per-theme `main()` |
| `cpf_sync/__init__.py` | modify | Provenance notes and the pin contract in the docstring |
| `cpf-data360-sync.qmd` | rewrite | One report section per theme; reference + index written once, index last; the final cell raises |
| `tests/fixtures/selection/` | new | A copy of the selection repository's layout: `themes.yaml`, `themes/planet.yaml`, `themes/infrastructure.yaml`, `schema/*.json` |
| `tests/fixtures/enriched_planet.yaml` | delete | Fixture for the old single-file format |
| `tests/conftest.py` | new | `selection` / `theme_docs` fixtures, `FakeConnectBoard`, `folder_board` |
| `tests/test_selection.py`, `tests/test_pin_store.py` | new | Loader and pin-store tests |
| `tests/test_indicator_yaml.py` | rewrite | `parse_theme()` tests |
| `tests/test_pipeline.py` | modify | `theme` key; per-theme runs, isolation, index, `main()` |
| `requirements.txt` | modify | `jsonschema` |
| `README.md`, `manifest.json` | modify | Contracts, settings, runbook, DEV and PROD; regenerated manifest |

---

### Task 1: Load the selection

**Files:**
- Create: `tests/fixtures/selection/themes.yaml`, `tests/fixtures/selection/themes/planet.yaml`, `tests/fixtures/selection/themes/infrastructure.yaml`, `tests/fixtures/selection/schema/themes-index.schema.json`, `tests/fixtures/selection/schema/theme.schema.json`
- Create: `tests/conftest.py`
- Test: `tests/test_selection.py`
- Create: `cpf_sync/selection.py`
- Modify: `requirements.txt`

**Interfaces:**
- Consumes: the selection repository's layout and raw base URL (contract above).
- Produces:
  - `DEFAULT_SELECTION_REF = "main"`; `raw_base_url(ref=DEFAULT_SELECTION_REF) -> str`, the raw base URL of branch `ref`; `RAW_BASE_URL = raw_base_url()`, the `main` URL
  - `INDEX_FILE`, `INDEX_SCHEMA_FILE`, `THEME_SCHEMA_FILE`
  - `Selection(themes: list[dict], theme_schema: dict, read: Callable[[str], str])`, a frozen dataclass. `themes` holds the `{id, name, file}` rows in index order.
  - `validate(doc, schema, what) -> None`: raises `ValueError("<what> does not match its schema at <path>: <message>")`.
  - `selection_reader(selection_dir=None, session=None, ref=DEFAULT_SELECTION_REF) -> Callable[[str], str]`: `ref` is ignored when `selection_dir` is given
  - `load_selection(selection_dir=None, session=None, ref=DEFAULT_SELECTION_REF) -> Selection`: raises `ValueError` for an index that fails its schema or repeats an id. HTTP errors propagate.
  - `load_theme_doc(selection, entry) -> dict`: parsed YAML, not yet validated. A missing file raises (`FileNotFoundError` locally, an HTTP error remotely).
  - Test fixtures `selection`, `theme_docs` and the constant `SELECTION_DIR` in `tests/conftest.py`.
- Reading `CPF_SELECTION_REF` from the environment is the caller's job (`pipeline.main()` and the `.qmd`, Tasks 4 and 5).

- [ ] **Step 1: Add the fixture selection checkout**

The fixture copies the selection repository's layout. `planet.yaml` is a small Planet list (three sectors, five indicators, one `sector_mean: false`). `infrastructure.yaml` is the shared Infrastructure fixture from the contract, verbatim. `safely_managed_drinking_water` appears in both files, so a `short_name` is shared across themes. The two files also share a sector name, `Water`.

Create `tests/fixtures/selection/themes.yaml`:

```yaml
# Test copy of the cpf-indicator-selection layout: the index, two theme files
# and the two JSON Schemas (copied from that repository's schema/ folder).
themes:
  - id: planet
    name: Planet
    file: themes/planet.yaml
  - id: infrastructure
    name: Infrastructure
    file: themes/infrastructure.yaml
```

Create `tests/fixtures/selection/themes/planet.yaml`:

```yaml
# Small Planet list (3 sectors, 5 indicators). safely_managed_drinking_water
# also appears in infrastructure.yaml, as a series two themes share would.
sectors:
  - name: Agriculture
    indicators:
      - short_name: cereal_yield
        dataset_id: WB_WDI
        indicator_id: WB_WDI_AG_YLD_CREL_KG
        full_name: Cereal yield (kg per hectare)
        group: Production
        direction: higher_is_better
        label: Cereal yield
      - short_name: food_price_inflation
        dataset_id: FAO_CP
        indicator_id: FAO_CP_23014
        full_name: Food price inflation
        group: Food and Nutrition
        direction: lower_is_better
        label: Food price inflation
  - name: Climate change
    indicators:
      - short_name: consecutive_dry_days
        dataset_id: WB_CCKP
        indicator_id: WB_CCKP_CDD
        full_name: Number of Consecutive Dry Days
        group: Adaptation
        direction: lower_is_better
        label: Number of Consecutive Dry Days
      - short_name: total_ghg_emissions
        dataset_id: OWID_CB
        indicator_id: OWID_CB_TOTAL_GHG
        full_name: Total greenhouse gas emissions
        group: Mitigation
        direction: lower_is_better
        label: Total GHG emissions
        sector_mean: false
  - name: Water
    indicators:
      - short_name: safely_managed_drinking_water
        dataset_id: WB_WDI
        indicator_id: WB_WDI_SH_H2O_SMDW_ZS
        full_name: People using safely managed drinking water services (% of population)
        group: WASH
        direction: higher_is_better
        label: Safely managed drinking water services
```

Create `tests/fixtures/selection/themes/infrastructure.yaml`:

```yaml
sectors:
  - name: Energy
    indicators:
      - short_name: access_to_electricity
        dataset_id: WB_WDI
        indicator_id: WB_WDI_EG_ELC_ACCS_ZS
        full_name: Access to electricity (% of population)
        group: Access
        direction: higher_is_better
        label: Access to electricity
  - name: Water
    indicators:
      - short_name: safely_managed_drinking_water
        dataset_id: WB_WDI
        indicator_id: WB_WDI_SH_H2O_SMDW_ZS
        full_name: People using safely managed drinking water services (% of population)
        group: WASH
        direction: higher_is_better
        label: Safe drinking water
  - name: ICT and digital
    indicators:
      - short_name: internet_users
        dataset_id: WB_WDI
        indicator_id: WB_WDI_IT_NET_USER_ZS
        full_name: Individuals using the Internet (% of population)
        group: Access
        direction: higher_is_better
        label: Internet users
```

Create `tests/fixtures/selection/schema/themes-index.schema.json` (see Global Constraints → Schema files):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://raw.githubusercontent.com/WB-DECIS/cpf-indicator-selection/main/schema/themes-index.schema.json",
  "title": "CPF themes index (themes.yaml)",
  "description": "Ordered list of published themes. Order is the tab order in the app; listing a theme publishes it.",
  "type": "object",
  "additionalProperties": false,
  "required": ["themes"],
  "properties": {
    "themes": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["id", "name", "file"],
        "properties": {
          "id": {
            "description": "Pin-name suffix in the sync job and Shiny module namespace in the app.",
            "type": "string",
            "pattern": "^[a-z][a-z0-9_]*$"
          },
          "name": {
            "description": "Display name, shown as the tab label.",
            "type": "string",
            "minLength": 1
          },
          "file": {
            "description": "Path of the theme's list, relative to the repository root.",
            "type": "string",
            "minLength": 1
          }
        }
      }
    }
  }
}
```

Create `tests/fixtures/selection/schema/theme.schema.json`:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://raw.githubusercontent.com/WB-DECIS/cpf-indicator-selection/main/schema/theme.schema.json",
  "title": "CPF theme indicator list (themes/<id>.yaml)",
  "description": "One theme's sectors and indicators. List order is display order.",
  "type": "object",
  "additionalProperties": false,
  "required": ["sectors"],
  "properties": {
    "sectors": {
      "type": "array",
      "minItems": 1,
      "items": { "$ref": "#/$defs/sector" }
    }
  },
  "$defs": {
    "text": { "type": "string", "minLength": 1 },
    "sector": {
      "type": "object",
      "additionalProperties": false,
      "required": ["name", "indicators"],
      "properties": {
        "name": { "$ref": "#/$defs/text" },
        "indicators": {
          "type": "array",
          "minItems": 1,
          "items": { "$ref": "#/$defs/indicator" }
        }
      }
    },
    "indicator": {
      "type": "object",
      "additionalProperties": false,
      "required": ["short_name", "dataset_id", "indicator_id", "full_name", "group", "direction", "label"],
      "properties": {
        "short_name": { "$ref": "#/$defs/text" },
        "dataset_id": { "$ref": "#/$defs/text" },
        "indicator_id": { "$ref": "#/$defs/text" },
        "full_name": { "$ref": "#/$defs/text" },
        "group": { "$ref": "#/$defs/text" },
        "direction": { "enum": ["higher_is_better", "lower_is_better"] },
        "label": { "$ref": "#/$defs/text" },
        "sector_mean": {
          "description": "false keeps the indicator in the per-indicator views but out of its sector's average. Default true.",
          "type": "boolean"
        }
      }
    }
  }
}
```

- [ ] **Step 2: Write the failing tests**

Create `tests/conftest.py`:

```python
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
```

Create `tests/test_selection.py`:

```python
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
```

- [ ] **Step 3: Run them to verify they fail**

Run: `python -m pytest -q tests/test_selection.py`
Expected: collection error: `ModuleNotFoundError: No module named 'cpf_sync.selection'`.

- [ ] **Step 4: Add the dependency**

In `requirements.txt`, directly after the line

```
pyyaml>=6          # enriched-YAML parsing (NB: transitive-only in cpf-api; explicit here)
```

add

```
jsonschema>=4.18   # validates the selection against cpf-indicator-selection's schema/
```

Then install it: `uv pip install -r requirements.txt`.

- [ ] **Step 5: Implement the loader**

Create `cpf_sync/selection.py`:

```python
"""
selection.py
============
Layer 1 – load the indicator selection from ``cpf-indicator-selection``.

That repository holds an ordered index, ``themes.yaml`` (``{id, name, file}``
per theme; its order is the app's tab order), one list per theme under
``themes/``, and the JSON Schemas both files must satisfy under ``schema/``.
The sync validates against those same schema files, read from the same place as
the lists, so the two repositories cannot drift apart.

Source: a local checkout when ``selection_dir`` is given (``CPF_SELECTION_DIR``
— tests and the local chain), else the raw files on branch ``ref``
(``CPF_SELECTION_REF``: ``main`` for PROD, ``DEV`` for the DEV chain). ``ref``
is ignored when a local checkout is given.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import yaml

DEFAULT_SELECTION_REF = "main"


def raw_base_url(ref: str = DEFAULT_SELECTION_REF) -> str:
    """The raw-file base URL of ``cpf-indicator-selection`` on branch ``ref``."""
    return f"https://raw.githubusercontent.com/WB-DECIS/cpf-indicator-selection/{ref}/"


RAW_BASE_URL = raw_base_url()   # the main branch (PROD)
INDEX_FILE = "themes.yaml"
INDEX_SCHEMA_FILE = "schema/themes-index.schema.json"
THEME_SCHEMA_FILE = "schema/theme.schema.json"


@dataclass(frozen=True)
class Selection:
    """The validated index plus what is needed to read and check each theme file."""

    themes: list[dict]            # [{id, name, file}] in themes.yaml order
    theme_schema: dict            # schema/theme.schema.json
    read: Callable[[str], str]    # reads a path relative to the selection root


def validate(doc, schema: dict, what: str) -> None:
    """Raise ``ValueError`` naming ``what`` when ``doc`` does not match ``schema``."""
    error = jsonschema.exceptions.best_match(
        jsonschema.Draft202012Validator(schema).iter_errors(doc)
    )
    if error is not None:
        where = "/".join(str(p) for p in error.absolute_path) or "(root)"
        raise ValueError(f"{what} does not match its schema at {where}: {error.message}")


def selection_reader(selection_dir: str | Path | None = None, session=None,
                     ref: str = DEFAULT_SELECTION_REF) -> Callable[[str], str]:
    """Return ``read(relative_path) -> text`` over a local checkout or branch ``ref``."""
    if selection_dir:
        root = Path(selection_dir)

        def read_local(rel: str) -> str:
            return (root / rel).read_text(encoding="utf-8")

        return read_local

    import requests

    sess = session or requests.Session()
    base_url = raw_base_url(ref)

    def read_remote(rel: str) -> str:
        resp = sess.get(base_url + rel, timeout=30)
        resp.raise_for_status()
        return resp.text

    return read_remote


def load_selection(selection_dir: str | Path | None = None, session=None,
                   ref: str = DEFAULT_SELECTION_REF) -> Selection:
    """
    Read and validate ``themes.yaml`` and read the theme schema.

    Raises ``ValueError`` when the index fails its schema or repeats a theme id.
    Theme files are read later, one at a time (``load_theme_doc``), so a broken
    or missing file fails only its own theme.
    """
    read = selection_reader(selection_dir, session=session, ref=ref)
    index = yaml.safe_load(read(INDEX_FILE))
    index_schema = json.loads(read(INDEX_SCHEMA_FILE))
    theme_schema = json.loads(read(THEME_SCHEMA_FILE))

    validate(index, index_schema, INDEX_FILE)
    seen: set[str] = set()
    for entry in index["themes"]:
        if entry["id"] in seen:
            raise ValueError(f"duplicate theme id {entry['id']!r} in {INDEX_FILE}")
        seen.add(entry["id"])

    return Selection(themes=index["themes"], theme_schema=theme_schema, read=read)


def load_theme_doc(selection: Selection, entry: dict) -> dict:
    """Read and parse one listed theme file (not yet validated)."""
    return yaml.safe_load(selection.read(entry["file"]))
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -m pytest -q tests/test_selection.py`
Expected: `13 passed`.

Run: `python -m pytest -q`
Expected: `72 passed`.

- [ ] **Step 7: Commit**

```bash
git add cpf_sync/selection.py tests/conftest.py tests/test_selection.py tests/fixtures/selection requirements.txt
git commit -m "feat: load the multi-theme indicator selection and its schemas"
```

---

### Task 2: Parse one theme file

**Files:**
- Modify: `cpf_sync/indicator_yaml.py`
- Test: `tests/test_indicator_yaml.py` (replaced)

**Interfaces:**
- Consumes: `selection.validate()`; the `selection` / `theme_docs` fixtures.
- Produces:
  - `norm_sector(name) -> str`, which mirrors cpf-report's `.norm_sector()`.
  - `parse_theme(doc, theme_id, schema) -> IndicatorSelection`. It raises `ValueError` starting `theme '<id>'` on a schema failure, a duplicate `short_name` or a duplicate normalised sector name. Sector names are used as written. `metadata[short]` gains `sector_mean` (default `True`). `records` keep the seven keys and list order.
- The old `parse_indicator_selection()` and its loaders stay until Task 4, because `pipeline.main()` still calls them. Their tests go now.

- [ ] **Step 1: Write the failing tests**

Replace the whole of `tests/test_indicator_yaml.py` with:

```python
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
    }
    assert [s["short_name"] for s in planet.fetch_specs] == planet.selection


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
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m pytest -q tests/test_indicator_yaml.py`
Expected: collection error: `ImportError: cannot import name 'norm_sector' from 'cpf_sync.indicator_yaml'`.

- [ ] **Step 3: Implement `parse_theme()`**

In `cpf_sync/indicator_yaml.py`:

1. Replace

   ```python
   import yaml
   ```

   with

   ```python
   import yaml

   from cpf_sync.selection import validate
   ```

2. Replace

   ```python
       """Everything the app needs from the enriched YAML, for one pillar."""

       selection: list[str]          # ordered short_names (document order)
       metadata: dict[str, dict]     # short_name -> {direction, sector, full_name, sub_category, label}
   ```

   with

   ```python
       """Everything the pipeline needs from one theme file."""

       selection: list[str]          # ordered short_names (list order)
       metadata: dict[str, dict]     # short_name -> {direction, sector, full_name, sub_category,
                                     #                label, sector_mean}
   ```

3. Append to the end of the file:

   ```python


   def norm_sector(name: str) -> str:
       """Sector-name key ignoring case, spaces and underscores (cpf-report's ``.norm_sector()``)."""
       return " ".join(name.replace("_", " ").split()).lower()


   def parse_theme(doc: dict, theme_id: str, schema: dict) -> IndicatorSelection:
       """
       Turn one theme file (``themes/<id>.yaml``) into an :class:`IndicatorSelection`.

       Validates ``doc`` against ``schema`` (the selection repository's
       ``schema/theme.schema.json``), then the rules a JSON Schema cannot express:
       ``short_name`` unique within the file, and sector names unique after
       ``norm_sector``. Raises ``ValueError`` naming the theme on any failure.

       Sector names are used exactly as written. List order is kept everywhere: it
       is the display order of sectors, sub-categories and indicators in the app.
       """
       validate(doc, schema, f"theme {theme_id!r}")

       selection: list[str] = []
       metadata: dict[str, dict] = {}
       fetch_specs: list[dict] = []
       records: list[dict] = []
       sector_keys: set[str] = set()

       for sector_entry in doc["sectors"]:
           sector = sector_entry["name"]
           if norm_sector(sector) in sector_keys:
               raise ValueError(
                   f"theme {theme_id!r}: duplicate sector {sector!r} "
                   "(sector names must differ ignoring case, spaces and underscores)"
               )
           sector_keys.add(norm_sector(sector))

           for entry in sector_entry["indicators"]:
               short = entry["short_name"]
               if short in metadata:
                   raise ValueError(f"theme {theme_id!r}: duplicate short_name {short!r}")

               metadata[short] = {
                   "direction": entry["direction"],
                   "sector": sector,
                   "full_name": entry["full_name"],
                   "sub_category": entry["group"],
                   "label": entry["label"],
                   "sector_mean": entry.get("sector_mean", True),
               }
               fetch_specs.append({
                   "short_name": short,
                   "dataset_id": entry["dataset_id"],
                   "indicator_id": entry["indicator_id"],
               })
               records.append({
                   "short_name": short,
                   "indicator_id": entry["indicator_id"],
                   "full_name": entry["full_name"],
                   "sector": sector,
                   "direction": entry["direction"],
                   "sub_category": entry["group"],
                   "label": entry["label"],
               })
               selection.append(short)

       return IndicatorSelection(
           selection=selection,
           metadata=metadata,
           fetch_specs=fetch_specs,
           records=records,
       )
   ```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest -q tests/test_indicator_yaml.py`
Expected: `20 passed`.

Run: `python -m pytest -q`
Expected: `78 passed` (the 14 old `parse_indicator_selection` tests are gone; 20 new ones are in).

- [ ] **Step 5: Commit**

```bash
git add cpf_sync/indicator_yaml.py tests/test_indicator_yaml.py
git commit -m "feat: parse a theme file with sector names, sector_mean and the shared schema"
```

---

### Task 3: Per-theme pin names, the reference and the index

**Files:**
- Modify: `cpf_sync/pin_store.py`
- Modify: `tests/conftest.py`
- Test: `tests/test_pin_store.py`

**Interfaces:**
- Consumes: pins-python 0.9.1 (`pins.boards.BoardRsConnect`, `board.user_name`, `pin_write` / `pin_exists` / `pin_read`).
- Produces:
  - `resolve_pin_prefix(raw) -> str`: `""` when unset; raises `ValueError` unless it matches `^[a-z0-9_]*$`
  - `PIN_PREFIX` (from `CPF_PIN_PREFIX`), `REF_PIN` (from `CPF_PIN_REFERENCE`, default `PIN_PREFIX + "cpf_country_reference"`), `THEMES_PIN` (from `CPF_PIN_THEMES`, default `PIN_PREFIX + "cpf_themes"`), `OBS_PIN_PREFIX = "cpf_observations_"`, `META_PIN_PREFIX = "cpf_metadata_"`. An explicit `CPF_PIN_REFERENCE` / `CPF_PIN_THEMES` is used as given.
  - `qualify_pin_name(board, name) -> str`
  - `write_theme(board, theme_id, data, metadata, prefix=PIN_PREFIX) -> (observations_pin, metadata_pin)`, both as written: `prefix + "cpf_observations_" + theme_id`, then qualified
  - `write_reference(board, ref, name=REF_PIN) -> str`
  - `write_index(board, index, name=THEMES_PIN) -> str`
  - `read_index(board, name=THEMES_PIN) -> dict | None`: `None` when there is no index yet
  - Test fixtures `FakeConnectBoard` (default `user_name="sync_owner"`), `connect_board`, `folder_board`
- `OBS_PIN`, `META_PIN` and `write_snapshot()` stay until Task 4, for the same reason as in Task 2.
- The pin-name settings are read once, at import. The prefix tests reload `pin_store` under a patched environment and reload it again afterwards.

- [ ] **Step 1: Add the board fixtures**

In `tests/conftest.py` replace

```python
import pytest

from cpf_sync.selection import load_selection, load_theme_doc
```

with

```python
import pins
import pytest
from pins.boards import BoardRsConnect

from cpf_sync.selection import load_selection, load_theme_doc
```

and append to the end of the file:

```python


class FakeConnectBoard(BoardRsConnect):
    """
    A Posit Connect board that never touches the network: it has a fixed
    ``user_name`` and keeps written pins in a dict. ``isinstance(board,
    BoardRsConnect)`` holds, which is what pin-name qualification checks.
    """

    def __init__(self, user_name: str = "sync_owner"):
        self.user_name = user_name   # shadows the cached property that calls the API
        self.pins: dict[str, object] = {}

    def pin_write(self, x, name, type=None, **kwargs):
        self.pins[name] = x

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
```

- [ ] **Step 2: Write the failing tests**

Create `tests/test_pin_store.py`:

```python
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
```

- [ ] **Step 3: Run them to verify they fail**

Run: `python -m pytest -q tests/test_pin_store.py`
Expected: collection error: `ImportError: cannot import name 'THEMES_PIN' from 'cpf_sync.pin_store'`.

- [ ] **Step 4: Implement the writes**

Replace the whole of `cpf_sync/pin_store.py` with:

```python
"""
pin_store.py
============
Layer 1 – storage seam backed by the ``pins`` library (write side).

The refresh job publishes, for every theme ``<id>`` in the selection index:

  * ``cpf_observations_<id>``  – tidy indicator observations (parquet)
  * ``cpf_metadata_<id>``      – indicator_metadata + selection + records +
                                 fetch_report + provenance (json)

and, once per run, shared by every theme:

  * ``cpf_country_reference``  – country reference table (parquet)
  * ``cpf_themes``             – the themes index (json), written LAST; it lists
                                 every pin name exactly as written, and cpf-api
                                 reads the pins through it

Board selection is by environment variable so the same code path serves local
development and Posit Connect:

  * ``CPF_PINS_BOARD=folder`` (default) → ``pins.board_folder(CPF_PINS_FOLDER)``
    (default folder ``data/pins``) — a local board, no server needed.
  * ``CPF_PINS_BOARD=connect``          → ``pins.board_connect()`` — reads
    ``CONNECT_SERVER`` + ``CONNECT_API_KEY`` from the environment (Posit Connect
    auto-injects both into deployed content at run time).

Pin names follow the board: pins-python accepts only ``owner/name`` on Connect
and only bare names on a folder board, so on Connect a bare name is qualified
with the account the job runs as (``board.user_name``). A name that already
contains ``/`` is kept. The shared pins' names are overridable with
``CPF_PIN_REFERENCE`` and ``CPF_PIN_THEMES``; an explicit value is used as given.

``CPF_PIN_PREFIX`` (default empty; ``dev_`` for the DEV chain) is prepended to
every derived and default name — ``cpf_themes``, ``cpf_country_reference``,
``cpf_observations_<id>``, ``cpf_metadata_<id>`` — before owner qualification,
so a DEV run writes ``<owner>/dev_cpf_themes`` and never touches the PROD pins.
"""
from __future__ import annotations

import os
import re

import pandas as pd

# OBS_PIN, META_PIN and write_snapshot() serve the single-theme main(); they go
# when main() moves to per-theme pins.
OBS_PIN = os.getenv("CPF_PIN_OBSERVATIONS", "cpf_observations")
META_PIN = os.getenv("CPF_PIN_METADATA", "cpf_metadata")


def resolve_pin_prefix(raw: str | None) -> str:
    """Parse ``CPF_PIN_PREFIX``: unset means none; anything outside ``[a-z0-9_]`` raises."""
    prefix = raw or ""
    if not re.fullmatch(r"[a-z0-9_]*", prefix):
        raise ValueError(f"CPF_PIN_PREFIX must match ^[a-z0-9_]*$, got {prefix!r}")
    return prefix


PIN_PREFIX = resolve_pin_prefix(os.getenv("CPF_PIN_PREFIX"))
REF_PIN = os.getenv("CPF_PIN_REFERENCE", PIN_PREFIX + "cpf_country_reference")
THEMES_PIN = os.getenv("CPF_PIN_THEMES", PIN_PREFIX + "cpf_themes")

OBS_PIN_PREFIX = "cpf_observations_"
META_PIN_PREFIX = "cpf_metadata_"


def get_board():
    """Return the configured pins board (local folder by default)."""
    import pins

    if os.getenv("CPF_PINS_BOARD", "folder") == "connect":
        return pins.board_connect()  # reads CONNECT_SERVER + CONNECT_API_KEY
    folder = os.getenv("CPF_PINS_FOLDER", "data/pins")
    os.makedirs(folder, exist_ok=True)
    return pins.board_folder(folder)


def write_snapshot(board, data: pd.DataFrame, ref: pd.DataFrame, metadata: dict) -> None:
    """
    Publish the three pins. ``metadata`` must carry at least
    ``indicator_metadata``, ``selection`` and ``records`` (plus any provenance
    such as ``generated_at`` / ``fetch_report``).
    """
    board.pin_write(data, OBS_PIN, type="parquet",
                    description="CPF tidy indicator observations (Data360)")
    board.pin_write(ref, REF_PIN, type="parquet",
                    description="CPF country classification reference (FMR)")
    board.pin_write(metadata, META_PIN, type="json",
                    description="CPF indicator metadata + selection + fetch report")


def qualify_pin_name(board, name: str) -> str:
    """The name to write ``name`` under on ``board`` (``owner/name`` on Connect)."""
    from pins.boards import BoardRsConnect

    if "/" in name or not isinstance(board, BoardRsConnect):
        return name
    return f"{board.user_name}/{name}"


def write_theme(board, theme_id: str, data: pd.DataFrame, metadata: dict,
                prefix: str = PIN_PREFIX) -> tuple[str, str]:
    """Publish one theme's two pins; returns ``(observations_pin, metadata_pin)`` as written."""
    obs_name = qualify_pin_name(board, prefix + OBS_PIN_PREFIX + theme_id)
    meta_name = qualify_pin_name(board, prefix + META_PIN_PREFIX + theme_id)
    board.pin_write(data, obs_name, type="parquet",
                    description=f"CPF tidy indicator observations (Data360), theme {theme_id}")
    board.pin_write(metadata, meta_name, type="json",
                    description=f"CPF indicator metadata + selection + fetch report, theme {theme_id}")
    return obs_name, meta_name


def write_reference(board, ref: pd.DataFrame, name: str = REF_PIN) -> str:
    """Publish the shared country reference; returns the name written."""
    name = qualify_pin_name(board, name)
    board.pin_write(ref, name, type="parquet",
                    description="CPF country classification reference (FMR)")
    return name


def write_index(board, index: dict, name: str = THEMES_PIN) -> str:
    """Publish the themes index — the run's last write; returns the name written."""
    name = qualify_pin_name(board, name)
    board.pin_write(index, name, type="json",
                    description="CPF themes index: the pins cpf-api reads, per theme")
    return name


def read_index(board, name: str = THEMES_PIN) -> dict | None:
    """The previously published themes index, or ``None`` if there is none yet."""
    name = qualify_pin_name(board, name)
    if not board.pin_exists(name):
        return None
    return board.pin_read(name)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -m pytest -q tests/test_pin_store.py`
Expected: `17 passed`.

Run: `python -m pytest -q`
Expected: `95 passed`.

- [ ] **Step 6: Commit**

```bash
git add cpf_sync/pin_store.py tests/conftest.py tests/test_pin_store.py
git commit -m "feat: write per-theme pins, the shared reference and the themes index under board-qualified names"
```

---

### Task 4: Refresh every theme, with isolation, and write the index last

**Files:**
- Modify: `tests/test_pipeline.py`
- Rewrite: `cpf_sync/pipeline.py`, `cpf_sync/indicator_yaml.py`
- Modify: `cpf_sync/pin_store.py`, `cpf_sync/__init__.py`
- Delete: `tests/fixtures/enriched_planet.yaml`

**Interfaces:**
- Consumes: `load_selection` / `load_theme_doc` (Task 1), `parse_theme` (Task 2), `write_theme` / `write_reference` / `write_index` / `read_index` (Task 3); unchanged `fetch_all_observations`, `assemble_data`, `make_fetch_progress`, `resolve_indicator_limit`.
- Produces:
  - `ThemeResult(theme_id, theme_name, ok, error=None, sel=None, report=[], metadata=None, n_rows=0, observations_pin=None, metadata_pin=None, generated_at=None)`
  - `build_snapshot_payload(sel, data, report, theme, n_ref_countries, generated_at)`: writes the key `theme` in place of `pillar`.
  - `sectors_without_data(sel, data, report) -> list[str]`. It counts only sectors with at least one fetched indicator, so a `CPF_MAX_INDICATORS` cap does not fail the sectors it never reached.
  - `run_theme(entry, selection, ref, board, *, session=None, time_from=DEFAULT_TIME_FROM, limit=None, on_progress=None, generated_at=None) -> ThemeResult`. It never raises for a problem with the theme itself.
  - `build_index(previous, themes, results, reference_name, generated_at) -> dict`: the contract shape; `INDEX_SCHEMA_VERSION = 1`.
  - `resolve_theme_filter(raw) -> list[str] | None`, `select_themes(themes, only) -> list[dict]` (raises on an unknown id), `check_partial_publish(board_target, limit, only, allow) -> None`, `raise_for_failed_themes(results) -> None`
  - `main() -> list[ThemeResult]`: selection (`CPF_SELECTION_DIR`, else branch `CPF_SELECTION_REF`), then the reference (fetched once), then each theme, then the reference pin, then the index. It raises at the end if any theme failed.

- [ ] **Step 1: Write the failing tests**

In `tests/test_pipeline.py`:

1. Replace the header and imports:

   ```python
   """Tests for cpf_sync/pipeline.py orchestration helpers (Data360 fetch is mocked)."""

   import pandas as pd
   import pytest

   from cpf_sync import pipeline
   from cpf_sync.indicator_yaml import IndicatorSelection
   from cpf_sync.pipeline import (
       RAW_COLUMNS,
       assemble_data,
       build_snapshot_payload,
       fetch_all_observations,
       make_fetch_progress,
       resolve_indicator_limit,
   )
   ```

   with

   ```python
   """Tests for cpf_sync/pipeline.py orchestration helpers (Data360 fetch is mocked)."""

   from pathlib import Path

   import pandas as pd
   import pins
   import pytest

   from cpf_sync import pipeline
   from cpf_sync.indicator_yaml import IndicatorSelection
   from cpf_sync.pipeline import (
       RAW_COLUMNS,
       ThemeResult,
       assemble_data,
       build_index,
       build_snapshot_payload,
       check_partial_publish,
       fetch_all_observations,
       make_fetch_progress,
       resolve_indicator_limit,
       resolve_theme_filter,
       run_theme,
       select_themes,
   )

   SELECTION_DIR = Path(__file__).parent / "fixtures" / "selection"
   ```

2. In `test_build_snapshot_payload_drops_indicators_without_data`, replace `pillar="planet", n_ref_countries=1` with `theme="planet", n_ref_countries=1`, and replace

   ```python
       assert payload["pillar"] == "planet"
   ```

   with

   ```python
       assert payload["theme"] == "planet"
       assert "pillar" not in payload
   ```

3. Append to the end of the file:

   ```python


   def test_build_snapshot_payload_keeps_list_order_of_surviving_records():
       # List order is display order, and it is not alphabetical here.
       meta = {s: {"direction": "higher_is_better", "sector": "S", "full_name": s,
                   "sub_category": "G", "label": s, "sector_mean": True}
               for s in ["zeta", "alpha", "mu", "beta"]}
       records = [{"short_name": s, "indicator_id": s.upper(), "full_name": s, "sector": "S",
                   "direction": "higher_is_better", "sub_category": "G", "label": s}
                  for s in meta]
       sel = IndicatorSelection(selection=list(meta), metadata=meta, fetch_specs=[],
                                records=records)
       data = pd.DataFrame({"indicator_short": ["beta", "zeta", "mu"], "country_code": ["PER"] * 3,
                            "year": [2020] * 3, "value": [1.0] * 3})
       payload = build_snapshot_payload(sel, data, [], "planet", 1, "2026-09-25T00:00:00+00:00")
       assert [r["short_name"] for r in payload["records"]] == ["zeta", "mu", "beta"]
       assert payload["selection"] == ["zeta", "mu", "beta"]
       assert payload["indicator_metadata"]["alpha"]["sector_mean"] is True


   # ── multi-theme runs ──────────────────────────────────────────────────────

   def fake_data360(no_data=()):
       """A fetch_indicator_observations stand-in: one PER row per indicator, except `no_data`."""
       def fetch(db, ind, time_from=None, session=None):
           if ind in no_data:
               return pd.DataFrame(columns=["REF_AREA", "TIME_PERIOD", "OBS_VALUE"])
           return pd.DataFrame([{"REF_AREA": "PER", "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}])
       return fetch


   def _entry(selection, theme_id):
       return next(t for t in selection.themes if t["id"] == theme_id)


   def test_run_theme_publishes_both_pins(monkeypatch, selection, folder_board):
       monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
       result = run_theme(_entry(selection, "planet"), selection, _ref(), folder_board,
                          generated_at="2026-09-25T00:00:00+00:00")
       assert result.ok and result.error is None
       assert (result.observations_pin, result.metadata_pin) == (
           "cpf_observations_planet", "cpf_metadata_planet")
       meta = folder_board.pin_read("cpf_metadata_planet")
       assert meta["theme"] == "planet"
       assert meta["generated_at"] == result.generated_at == "2026-09-25T00:00:00+00:00"
       assert meta["indicator_metadata"]["total_ghg_emissions"]["sector_mean"] is False
       assert [r["short_name"] for r in meta["records"]] == [
           "cereal_yield", "food_price_inflation", "consecutive_dry_days",
           "total_ghg_emissions", "safely_managed_drinking_water",
       ]
       obs = folder_board.pin_read("cpf_observations_planet")
       assert list(obs.columns) == RAW_COLUMNS + ["region_code", "income_group_code"]
       assert len(obs) == result.n_rows == 5


   def test_same_short_name_in_two_themes_stays_per_theme(monkeypatch, selection, folder_board):
       monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
       for theme_id in ("planet", "infrastructure"):
           assert run_theme(_entry(selection, theme_id), selection, _ref(), folder_board).ok
       short = "safely_managed_drinking_water"
       planet = folder_board.pin_read("cpf_metadata_planet")["indicator_metadata"][short]
       infra = folder_board.pin_read("cpf_metadata_infrastructure")["indicator_metadata"][short]
       assert (planet["label"], infra["label"]) == (
           "Safely managed drinking water services", "Safe drinking water")
       infra_obs = folder_board.pin_read("cpf_observations_infrastructure")
       assert set(infra_obs["sector"]) == {"Energy", "Water", "ICT and digital"}


   def test_theme_with_an_empty_sector_is_not_published(monkeypatch, selection, folder_board):
       # Infrastructure's only Water indicator returns nothing → its Water sector is empty.
       monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                           fake_data360(no_data={"WB_WDI_SH_H2O_SMDW_ZS"}))
       result = run_theme(_entry(selection, "infrastructure"), selection, _ref(), folder_board)
       assert not result.ok
       assert "no indicator data for sector(s): ['Water']" in result.error
       assert folder_board.pin_list() == []


   def test_theme_failing_validation_is_not_published(monkeypatch, selection, folder_board):
       monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
       broken = dict(selection.themes[0], file="themes/missing.yaml")
       result = run_theme(broken, selection, _ref(), folder_board)
       assert not result.ok and "FileNotFoundError" in result.error
       assert folder_board.pin_list() == []


   def test_limit_checks_only_the_sectors_it_fetched(monkeypatch, selection, folder_board):
       # CPF_MAX_INDICATORS=2 fetches only Agriculture; the untouched sectors do not fail it.
       monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
       result = run_theme(_entry(selection, "planet"), selection, _ref(), folder_board, limit=2)
       assert result.ok
       assert folder_board.pin_read("cpf_metadata_planet")["selection"] == [
           "cereal_yield", "food_price_inflation"]


   THEMES = [
       {"id": "planet", "name": "Planet", "file": "themes/planet.yaml"},
       {"id": "infrastructure", "name": "Infrastructure", "file": "themes/infrastructure.yaml"},
   ]


   def _published(theme_id, owner="", at="2026-09-25T10:00:00+00:00"):
       return ThemeResult(theme_id=theme_id, theme_name=theme_id.title(), ok=True,
                          observations_pin=f"{owner}cpf_observations_{theme_id}",
                          metadata_pin=f"{owner}cpf_metadata_{theme_id}", generated_at=at)


   def test_build_index_lists_names_as_written_in_index_order():
       index = build_index(
           None, THEMES,
           [_published("infrastructure", "sync_owner/"), _published("planet", "sync_owner/")],
           "sync_owner/cpf_country_reference", "2026-09-25T10:05:00+00:00",
       )
       assert index == {
           "schema_version": 1,
           "generated_at": "2026-09-25T10:05:00+00:00",
           "reference_pin": "sync_owner/cpf_country_reference",
           "themes": [
               {"theme_id": "planet", "theme_name": "Planet", "order": 1,
                "observations_pin": "sync_owner/cpf_observations_planet",
                "metadata_pin": "sync_owner/cpf_metadata_planet",
                "generated_at": "2026-09-25T10:00:00+00:00"},
               {"theme_id": "infrastructure", "theme_name": "Infrastructure", "order": 2,
                "observations_pin": "sync_owner/cpf_observations_infrastructure",
                "metadata_pin": "sync_owner/cpf_metadata_infrastructure",
                "generated_at": "2026-09-25T10:00:00+00:00"},
           ],
       }


   def test_build_index_keeps_the_previous_entry_of_a_failed_or_skipped_theme():
       previous = build_index(None, list(reversed(THEMES)),
                              [_published("planet", at="old"), _published("infrastructure", at="old")],
                              "cpf_country_reference", "old")
       failed = ThemeResult(theme_id="infrastructure", theme_name="Infrastructure", ok=False,
                            error="ValueError: boom")
       index = build_index(previous, THEMES, [_published("planet", at="new"), failed],
                           "cpf_country_reference", "new")
       assert [(t["theme_id"], t["order"], t["generated_at"]) for t in index["themes"]] == [
           ("planet", 1, "new"), ("infrastructure", 2, "old"),   # order re-numbered from THEMES
       ]
       # CPF_THEMES skipped planet: no result at all, previous entry kept.
       index = build_index(previous, THEMES, [], "cpf_country_reference", "new")
       assert [t["generated_at"] for t in index["themes"]] == ["old", "old"]


   def test_build_index_drops_themes_no_longer_listed():
       previous = build_index(None, THEMES, [_published("planet"), _published("infrastructure")],
                              "cpf_country_reference", "old")
       index = build_index(previous, THEMES[:1], [], "cpf_country_reference", "new")
       assert [t["theme_id"] for t in index["themes"]] == ["planet"]


   def test_build_index_leaves_out_a_new_theme_that_failed():
       failed = ThemeResult(theme_id="infrastructure", theme_name="Infrastructure", ok=False,
                            error="ValueError: boom")
       index = build_index(None, THEMES, [_published("planet"), failed], "cpf_country_reference", "t")
       assert [t["theme_id"] for t in index["themes"]] == ["planet"]


   @pytest.mark.parametrize("raw,expected", [
       (None, None), ("", None), (" , ", None),
       ("planet", ["planet"]), (" planet , infrastructure ", ["planet", "infrastructure"]),
   ])
   def test_resolve_theme_filter(raw, expected):
       assert resolve_theme_filter(raw) == expected


   def test_select_themes_keeps_index_order_and_rejects_unknown_ids():
       assert [t["id"] for t in select_themes(THEMES, ["infrastructure", "planet"])] == [
           "planet", "infrastructure"]
       assert select_themes(THEMES, None) == THEMES
       with pytest.raises(ValueError, match=r"unknown theme id\(s\) in CPF_THEMES: \['people'\]"):
           select_themes(THEMES, ["people"])


   @pytest.mark.parametrize("board,limit,only,allow,refused", [
       ("connect", 5, None, None, True),
       ("connect", None, ["planet"], None, True),
       ("connect", None, ["planet"], "1", False),
       ("connect", None, None, None, False),
       ("folder", 5, ["planet"], None, False),
   ])
   def test_check_partial_publish(board, limit, only, allow, refused):
       if refused:
           with pytest.raises(RuntimeError, match="CPF_ALLOW_PARTIAL_PUBLISH=1"):
               check_partial_publish(board, limit, only, allow)
       else:
           check_partial_publish(board, limit, only, allow)


   # ── main(): the whole run against a folder board ──────────────────────────

   @pytest.fixture
   def run_env(monkeypatch, tmp_path):
       """Env for main() on a folder board; the board records the order of its writes."""
       # Unversioned: two runs within one second would otherwise leave pin_read()
       # choosing between versions with the same timestamp.
       board = pins.board_folder(tmp_path / "pins", versioned=False)
       board.written = []
       write = board.pin_write

       def recording_write(x, name, **kwargs):
           board.written.append(name)
           return write(x, name, **kwargs)

       board.pin_write = recording_write
       monkeypatch.setattr(pipeline, "get_board", lambda: board)
       monkeypatch.setenv("CPF_SELECTION_DIR", str(SELECTION_DIR))
       monkeypatch.setenv("CPF_PINS_BOARD", "folder")
       for var in ("CPF_THEMES", "CPF_MAX_INDICATORS", "CPF_ALLOW_PARTIAL_PUBLISH",
                   "CPF_FETCH_PROGRESS_LOG"):
           monkeypatch.delenv(var, raising=False)
       monkeypatch.setattr(pipeline, "fetch_reference_payloads", lambda session=None: {})
       monkeypatch.setattr(pipeline, "load_country_reference", lambda payloads: _ref())
       monkeypatch.setattr(pipeline, "fetch_indicator_observations", fake_data360())
       return board


   def test_main_publishes_every_theme_then_the_index(run_env):
       results = pipeline.main()
       assert [r.theme_id for r in results] == ["planet", "infrastructure"]
       index = run_env.pin_read("cpf_themes")
       assert index["reference_pin"] == "cpf_country_reference"
       assert [(t["theme_id"], t["order"], t["observations_pin"]) for t in index["themes"]] == [
           ("planet", 1, "cpf_observations_planet"),
           ("infrastructure", 2, "cpf_observations_infrastructure"),
       ]
       assert run_env.written == [
           "cpf_observations_planet", "cpf_metadata_planet",
           "cpf_observations_infrastructure", "cpf_metadata_infrastructure",
           "cpf_country_reference", "cpf_themes",                  # the index is written last
       ]


   def test_main_isolates_a_failing_theme_and_raises_at_the_end(monkeypatch, run_env):
       pipeline.main()
       before = run_env.pin_read("cpf_themes")["themes"]
       monkeypatch.setattr(pipeline, "fetch_indicator_observations",
                           fake_data360(no_data={"WB_WDI_EG_ELC_ACCS_ZS"}))
       with pytest.raises(RuntimeError, match="infrastructure: ValueError: no indicator data"):
           pipeline.main()
       after = run_env.pin_read("cpf_themes")["themes"]
       assert after[1] == before[1]                                   # previous entry kept as it was
       assert after[0]["generated_at"] > before[0]["generated_at"]    # planet was republished
       assert run_env.written[-2:] == ["cpf_country_reference", "cpf_themes"]


   def test_main_cpf_themes_restricts_the_run(monkeypatch, run_env):
       monkeypatch.setenv("CPF_THEMES", "infrastructure")
       results = pipeline.main()
       assert [r.theme_id for r in results] == ["infrastructure"]
       assert [t["theme_id"] for t in run_env.pin_read("cpf_themes")["themes"]] == ["infrastructure"]


   def test_main_refuses_a_partial_publish_to_connect(monkeypatch, run_env):
       monkeypatch.setenv("CPF_PINS_BOARD", "connect")
       monkeypatch.setenv("CPF_THEMES", "planet")
       with pytest.raises(RuntimeError, match="Refusing to publish a PARTIAL run"):
           pipeline.main()
   ```

The `main()` tests use an **unversioned** folder board (`versioned=False`). Two renders within the same second produce index versions with equal timestamps, and `pin_read()` may then return the older one. Scheduled runs are hours apart, so production is not affected.

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m pytest -q tests/test_pipeline.py`
Expected: collection error: `ImportError: cannot import name 'ThemeResult' from 'cpf_sync.pipeline'`.

- [ ] **Step 3: Rewrite the pipeline**

Replace the whole of `cpf_sync/pipeline.py` with:

```python
"""
pipeline.py
===========
Refresh pipeline: for every theme in the indicator selection, pull its
indicator observations from Data360 and publish them as pins, then publish the
shared FMR country reference and, last, the themes index cpf-api reads at
startup.

Each theme is isolated: a theme whose file fails validation, or one of whose
sectors ends up with no indicator data, is not published — its previous pins
and index entry stay as they were — and the run fails at the end, after the
healthy themes are published.

The scheduled entry point is the Quarto document (``cpf-data360-sync.qmd``),
which calls these functions stage-by-stage and renders a report. ``main()`` is
retained as a plain-CLI fallback::

    python -m cpf_sync.pipeline                       # publish to the local pins board
    CPF_PINS_BOARD=connect python -m cpf_sync.pipeline   # publish to Posit Connect

Environment variables:
  * ``CPF_SELECTION_DIR``   – local cpf-indicator-selection checkout (else the
                              raw files on branch ``CPF_SELECTION_REF``)
  * ``CPF_SELECTION_REF``   – selection branch to read (default ``main``; ``DEV``
                              for the DEV chain); ignored with ``CPF_SELECTION_DIR``
  * ``CPF_THEMES``          – comma-separated theme ids to refresh (default all);
                              skipped themes keep their previous index entries
  * ``CPF_TIME_FROM``       – earliest year to fetch (default 2000)
  * ``CPF_MAX_INDICATORS``  – cap each theme to its first N indicators for local
                              testing (unset/<=0 = all). A set value publishes a
                              PARTIAL pin set — see the qmd report warning.
  * ``CPF_ALLOW_PARTIAL_PUBLISH=1`` – required to publish a ``CPF_THEMES`` or
                              ``CPF_MAX_INDICATORS`` run to the ``connect`` board.
  * ``CPF_FETCH_PROGRESS_LOG`` – optional file path; also append per-indicator
                              fetch progress here so a ``tail -f`` can watch a
                              full render live (local testing convenience).
  * pins board vars – see ``pin_store``.
"""
from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pandas as pd

from cpf_sync.data360_client import fetch_indicator_observations, normalize_observations
from cpf_sync.indicator_yaml import IndicatorSelection, parse_theme
from cpf_sync.pin_store import (
    get_board,
    read_index,
    write_index,
    write_reference,
    write_theme,
)
from cpf_sync.reference import _attach_classification_codes, load_country_reference
from cpf_sync.reference_client import fetch_reference_payloads
from cpf_sync.selection import (
    DEFAULT_SELECTION_REF,
    Selection,
    load_selection,
    load_theme_doc,
)

# Contract column order expected by the analysis pipeline (== old load_raw_data).
RAW_COLUMNS = [
    "sector", "indicator", "indicator_short",
    "country_code", "country", "year", "value",
]
DEFAULT_TIME_FROM = int(os.getenv("CPF_TIME_FROM", "2000"))
INDEX_SCHEMA_VERSION = 1


def build_session():
    """A requests.Session with retry/backoff for the batch pulls."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    retry = Retry(
        total=4,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=frozenset({"GET", "POST"}),
    )
    sess = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess


@dataclass
class ThemeResult:
    """What ``run_theme`` did for one theme; ``ok`` is False when nothing was published."""

    theme_id: str
    theme_name: str
    ok: bool
    error: str | None = None
    sel: IndicatorSelection | None = None
    report: list[dict] = field(default_factory=list)
    metadata: dict | None = None
    n_rows: int = 0
    observations_pin: str | None = None
    metadata_pin: str | None = None
    generated_at: str | None = None


def resolve_theme_filter(raw: str | None) -> list[str] | None:
    """Parse ``CPF_THEMES`` (comma-separated ids); unset/blank means every theme."""
    ids = [part.strip() for part in (raw or "").split(",") if part.strip()]
    return ids or None


def select_themes(themes: list[dict], only: list[str] | None) -> list[dict]:
    """The index entries to refresh, in index order. Unknown ids in ``only`` raise."""
    if only is None:
        return themes
    unknown = [t for t in only if t not in {e["id"] for e in themes}]
    if unknown:
        raise ValueError(f"unknown theme id(s) in CPF_THEMES: {unknown}")
    return [e for e in themes if e["id"] in only]


def check_partial_publish(board_target: str, limit: int | None,
                          only: list[str] | None, allow: str | None) -> None:
    """Refuse a limited run (``CPF_MAX_INDICATORS`` / ``CPF_THEMES``) on ``connect``."""
    if board_target == "connect" and (limit or only) and allow != "1":
        raise RuntimeError(
            "Refusing to publish a PARTIAL run to the 'connect' board: "
            "CPF_MAX_INDICATORS or CPF_THEMES is set with CPF_PINS_BOARD=connect. "
            "Set CPF_ALLOW_PARTIAL_PUBLISH=1 to override."
        )


def resolve_indicator_limit(raw: str | None) -> int | None:
    """
    Parse ``CPF_MAX_INDICATORS``. A positive int caps the run to the first N
    indicators; unset/blank/non-numeric/<=0 all mean "no limit" (full refresh).
    """
    if raw is None or str(raw).strip() == "":
        return None
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def make_fetch_progress(log_path: str | None = None) -> Callable[[dict], None]:
    """
    Build the per-indicator progress callback passed to ``fetch_all_observations``.

    Emits one clean line per indicator to stderr; if ``log_path`` is set, also
    appends the same line to that file (flushed) so a ``tail -f`` can watch a
    full ``quarto render`` live. The log is truncated at start so each run's file
    shows only that run. ASCII-only (``->``) to stay Windows cp1252-safe.
    """
    if log_path:
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write("")

    def _cb(event: dict) -> None:
        line = (f"[fetch] {event['i']}/{event['n']} {event['short_name']} "
                f"-> {event['status']} ({event['n_rows']} rows)")
        print(line, file=sys.stderr, flush=True)
        if log_path:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    return _cb


def fetch_all_observations(
    fetch_specs: list[dict],
    country_codes: set[str],
    session=None,
    time_from: int = DEFAULT_TIME_FROM,
    limit: int | None = None,
    on_progress: Callable[[dict], None] | None = None,
) -> tuple[pd.DataFrame, list[dict]]:
    """
    Fetch + normalise every indicator, filtered to reference countries.

    Returns the concatenated tidy frame
    ``[indicator_short, country_code, year, value]`` and a per-indicator
    ``fetch_report``. Per-indicator failures are isolated and reported.

    ``limit`` (if set) caps the run to the first N ``fetch_specs`` — a local
    testing knob (see ``CPF_MAX_INDICATORS``). ``on_progress`` (if set) is called
    once per indicator with an event dict ``{i, n, short_name, status, n_rows}``
    (``n`` is the post-limit count); see ``make_fetch_progress``.
    """
    specs = fetch_specs if limit is None else fetch_specs[:limit]
    n = len(specs)
    frames: list[pd.DataFrame] = []
    report: list[dict] = []

    for i, spec in enumerate(specs, start=1):
        short = spec["short_name"]
        try:
            raw = fetch_indicator_observations(
                spec["dataset_id"], spec["indicator_id"],
                time_from=time_from, session=session,
            )
            tidy = normalize_observations(raw, short)
        except Exception as exc:  # isolate one bad indicator from the whole run
            report.append({
                "short_name": short, "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "n_rows": 0, "n_countries": 0,
            })
            if on_progress is not None:
                on_progress({"i": i, "n": n, "short_name": short,
                             "status": "error", "n_rows": 0})
            continue

        tidy = tidy[tidy["country_code"].isin(country_codes)]
        n_rows = int(len(tidy))
        status = "ok" if n_rows else "empty"
        report.append({
            "short_name": short,
            "status": status,
            "n_rows": n_rows,
            "n_countries": int(tidy["country_code"].nunique()),
        })
        if on_progress is not None:
            on_progress({"i": i, "n": n, "short_name": short,
                         "status": status, "n_rows": n_rows})
        if n_rows:
            frames.append(tidy)

    if frames:
        data = pd.concat(frames, ignore_index=True)
    else:
        data = pd.DataFrame(columns=["indicator_short", "country_code", "year", "value"])
    return data, report


def assemble_data(data: pd.DataFrame, ref: pd.DataFrame, metadata: dict) -> pd.DataFrame:
    """
    Fill the legacy passthrough columns (sector / indicator / country) and attach
    region_code + income_group_code, producing the load_raw_data contract.
    """
    meta_df = pd.DataFrame(
        [
            {"indicator_short": k, "sector": v["sector"], "indicator": v["full_name"]}
            for k, v in metadata.items()
        ],
        columns=["indicator_short", "sector", "indicator"],
    )
    names = ref[["country_code", "country_name"]].rename(columns={"country_name": "country"})
    out = (
        data
        .merge(meta_df, on="indicator_short", how="left")
        .merge(names, on="country_code", how="left")
    )
    out = out[RAW_COLUMNS]
    return _attach_classification_codes(out, ref)


def build_snapshot_payload(sel, data: pd.DataFrame, report: list[dict], theme: str,
                           n_ref_countries: int, generated_at: str) -> dict:
    """Assemble the metadata pin payload; selection/records limited to indicators with data."""
    present = set(data["indicator_short"].unique())
    active = [s for s in sel.selection if s in present]
    return {
        "indicator_metadata": sel.metadata,
        "selection": active,
        "records": [r for r in sel.records if r["short_name"] in present],
        "generated_at": generated_at,
        "theme": theme,
        "n_countries_reference": n_ref_countries,
        "fetch_report": report,
    }


def sectors_without_data(sel, data: pd.DataFrame, report: list[dict]) -> list[str]:
    """
    Sectors, in list order, that had at least one indicator fetched but none
    with data. Sectors a ``CPF_MAX_INDICATORS`` cap left unfetched are not counted.
    """
    attempted = {r["short_name"] for r in report}
    present = set(data["indicator_short"].unique())
    sectors: dict[str, bool] = {}
    for short in sel.selection:
        if short in attempted:
            sector = sel.metadata[short]["sector"]
            sectors[sector] = sectors.get(sector, False) or short in present
    return [sector for sector, has_data in sectors.items() if not has_data]


def run_theme(entry: dict, selection: Selection, ref: pd.DataFrame, board, *,
              session=None, time_from: int = DEFAULT_TIME_FROM, limit: int | None = None,
              on_progress: Callable[[dict], None] | None = None,
              generated_at: str | None = None) -> ThemeResult:
    """
    Validate, fetch and publish one theme (``entry`` is its ``themes.yaml`` row).

    Never raises for a problem with the theme itself: a validation error, an
    unreadable file, a sector with no data or a failed write is returned as
    ``ok=False`` with nothing published for the theme.
    """
    result = ThemeResult(theme_id=entry["id"], theme_name=entry["name"], ok=False)
    try:
        result.sel = parse_theme(load_theme_doc(selection, entry), entry["id"],
                                 selection.theme_schema)
        country_codes = set(ref["country_code"].dropna())
        data, result.report = fetch_all_observations(
            result.sel.fetch_specs, country_codes, session=session, time_from=time_from,
            limit=limit, on_progress=on_progress,
        )
        data = assemble_data(data, ref, result.sel.metadata)
        empty = sectors_without_data(result.sel, data, result.report)
        if empty:
            raise ValueError(f"no indicator data for sector(s): {empty}")

        result.generated_at = generated_at or datetime.now(timezone.utc).isoformat()
        result.metadata = build_snapshot_payload(
            result.sel, data, result.report, entry["id"], len(country_codes),
            result.generated_at,
        )
        result.observations_pin, result.metadata_pin = write_theme(
            board, entry["id"], data, result.metadata,
        )
        result.n_rows = int(len(data))
        result.ok = True
    except Exception as exc:  # isolate one bad theme from the others
        result.error = f"{type(exc).__name__}: {exc}"
    return result


def build_index(previous: dict | None, themes: list[dict], results: list[ThemeResult],
                reference_name: str, generated_at: str) -> dict:
    """
    The themes index pin payload.

    One entry per theme listed in ``themes`` (``themes.yaml`` order, ``order``
    1-based): this run's pin names for a theme it published, else the theme's
    entry from the ``previous`` index (failed or skipped this run). A listed
    theme with neither is left out; a theme no longer listed is dropped.
    """
    previous_entries = {t["theme_id"]: t for t in (previous or {}).get("themes", [])}
    published = {r.theme_id: r for r in results if r.ok}
    entries = []
    for order, theme in enumerate(themes, start=1):
        if theme["id"] in published:
            r = published[theme["id"]]
            entry = {
                "theme_id": theme["id"], "theme_name": theme["name"], "order": order,
                "observations_pin": r.observations_pin, "metadata_pin": r.metadata_pin,
                "generated_at": r.generated_at,
            }
        elif theme["id"] in previous_entries:
            entry = {**previous_entries[theme["id"]], "order": order}
        else:
            continue
        entries.append(entry)
    return {
        "schema_version": INDEX_SCHEMA_VERSION,
        "generated_at": generated_at,
        "reference_pin": reference_name,
        "themes": entries,
    }


def raise_for_failed_themes(results: list[ThemeResult]) -> None:
    """Raise ``RuntimeError`` listing every theme this run did not publish."""
    failed = [r for r in results if not r.ok]
    if failed:
        raise RuntimeError(
            "Theme(s) not published; their previous pins and index entries are kept: "
            + "; ".join(f"{r.theme_id}: {r.error}" for r in failed)
        )


def main() -> list[ThemeResult]:
    """Refresh every selected theme, then the reference, then the index (last)."""
    session = build_session()
    board_target = os.getenv("CPF_PINS_BOARD", "folder")
    limit = resolve_indicator_limit(os.getenv("CPF_MAX_INDICATORS"))
    only = resolve_theme_filter(os.getenv("CPF_THEMES"))
    check_partial_publish(board_target, limit, only, os.getenv("CPF_ALLOW_PARTIAL_PUBLISH"))
    if limit is not None:
        print(f"[refresh] LIMIT ACTIVE - first {limit} indicators per theme "
              f"(CPF_MAX_INDICATORS); pins will be PARTIAL")

    print("[refresh] loading the indicator selection ...")
    selection = load_selection(os.getenv("CPF_SELECTION_DIR") or None, session=session,
                               ref=os.getenv("CPF_SELECTION_REF") or DEFAULT_SELECTION_REF)
    entries = select_themes(selection.themes, only)
    print(f"[refresh] themes: {[e['id'] for e in entries]}")

    print("[refresh] fetching FMR country reference ...")
    ref = load_country_reference(fetch_reference_payloads(session=session))
    print(f"[refresh] {ref['country_code'].nunique()} reference countries")

    board = get_board()
    progress = make_fetch_progress(os.getenv("CPF_FETCH_PROGRESS_LOG"))
    results = []
    for entry in entries:
        print(f"[refresh] theme {entry['id']}: fetching Data360 observations ...")
        result = run_theme(entry, selection, ref, board, session=session, limit=limit,
                           on_progress=progress)
        if result.ok:
            print(f"[refresh] theme {entry['id']}: published {result.observations_pin}, "
                  f"{result.metadata_pin} ({result.n_rows} rows, "
                  f"{len(result.metadata['selection'])} active indicators)")
        else:
            print(f"[refresh] theme {entry['id']}: NOT published - {result.error}")
        results.append(result)

    reference_name = write_reference(board, ref)
    index = build_index(read_index(board), selection.themes, results, reference_name,
                        datetime.now(timezone.utc).isoformat())
    index_name = write_index(board, index)
    print(f"[refresh] published {reference_name} and {index_name}: "
          f"{[t['theme_id'] for t in index['themes']]}")
    raise_for_failed_themes(results)
    return results


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Remove the single-theme path**

Nothing uses the old loaders any more.

1. Replace the whole of `cpf_sync/indicator_yaml.py` with the version below. It drops `RAW_URL`, `SECTOR_KEY_MAP`, `_VALID_DIRECTIONS`, `_REQUIRED_KEYS`, `load_enriched_yaml()`, `fetch_enriched_yaml_from_github()`, `parse_indicator_selection()` and the `pathlib` / `yaml` imports:

   ```python
   """
   indicator_yaml.py
   =================
   Layer 1 – parse one theme's indicator list (``themes/<id>.yaml`` in
   ``cpf-indicator-selection``; ``selection.py`` reads it).

   Theme file shape (checked against that repository's
   ``schema/theme.schema.json``)::

       sectors:
         - name: Agriculture            # display name, used as written
           indicators:
             - short_name: cereal_yield
               dataset_id: WB_WDI       # Data360 DATABASE_ID
               indicator_id: WB_WDI_AG_YLD_CREL_KG
               full_name: Cereal yield (kg per hectare)
               group: Production        # -> pipeline sub_category
               direction: higher_is_better
               label: Cereal yield
               sector_mean: false       # optional, default true

   ``parse_theme`` turns one theme file into the four structures the rest of the
   pipeline consumes.
   """
   from __future__ import annotations

   from dataclasses import dataclass

   from cpf_sync.selection import validate


   @dataclass(frozen=True)
   class IndicatorSelection:
       """Everything the pipeline needs from one theme file."""

       selection: list[str]          # ordered short_names (list order)
       metadata: dict[str, dict]     # short_name -> {direction, sector, full_name, sub_category,
                                     #                label, sector_mean}
       fetch_specs: list[dict]       # [{short_name, dataset_id, indicator_id}]
       records: list[dict]           # /indicators payload rows:
                                     # [{short_name, indicator_id, full_name, sector,
                                     #   direction, sub_category, label}]


   def norm_sector(name: str) -> str:
       """Sector-name key ignoring case, spaces and underscores (cpf-report's ``.norm_sector()``)."""
       return " ".join(name.replace("_", " ").split()).lower()


   def parse_theme(doc: dict, theme_id: str, schema: dict) -> IndicatorSelection:
       """
       Turn one theme file (``themes/<id>.yaml``) into an :class:`IndicatorSelection`.

       Validates ``doc`` against ``schema`` (the selection repository's
       ``schema/theme.schema.json``), then the rules a JSON Schema cannot express:
       ``short_name`` unique within the file, and sector names unique after
       ``norm_sector``. Raises ``ValueError`` naming the theme on any failure.

       Sector names are used exactly as written. List order is kept everywhere: it
       is the display order of sectors, sub-categories and indicators in the app.
       """
       validate(doc, schema, f"theme {theme_id!r}")

       selection: list[str] = []
       metadata: dict[str, dict] = {}
       fetch_specs: list[dict] = []
       records: list[dict] = []
       sector_keys: set[str] = set()

       for sector_entry in doc["sectors"]:
           sector = sector_entry["name"]
           if norm_sector(sector) in sector_keys:
               raise ValueError(
                   f"theme {theme_id!r}: duplicate sector {sector!r} "
                   "(sector names must differ ignoring case, spaces and underscores)"
               )
           sector_keys.add(norm_sector(sector))

           for entry in sector_entry["indicators"]:
               short = entry["short_name"]
               if short in metadata:
                   raise ValueError(f"theme {theme_id!r}: duplicate short_name {short!r}")

               metadata[short] = {
                   "direction": entry["direction"],
                   "sector": sector,
                   "full_name": entry["full_name"],
                   "sub_category": entry["group"],
                   "label": entry["label"],
                   "sector_mean": entry.get("sector_mean", True),
               }
               fetch_specs.append({
                   "short_name": short,
                   "dataset_id": entry["dataset_id"],
                   "indicator_id": entry["indicator_id"],
               })
               records.append({
                   "short_name": short,
                   "indicator_id": entry["indicator_id"],
                   "full_name": entry["full_name"],
                   "sector": sector,
                   "direction": entry["direction"],
                   "sub_category": entry["group"],
                   "label": entry["label"],
               })
               selection.append(short)

       return IndicatorSelection(
           selection=selection,
           metadata=metadata,
           fetch_specs=fetch_specs,
           records=records,
       )
   ```

2. In `cpf_sync/pin_store.py`, delete these four lines and the blank line after them:

   ```python
   # OBS_PIN, META_PIN and write_snapshot() serve the single-theme main(); they go
   # when main() moves to per-theme pins.
   OBS_PIN = os.getenv("CPF_PIN_OBSERVATIONS", "cpf_observations")
   META_PIN = os.getenv("CPF_PIN_METADATA", "cpf_metadata")
   ```

   Then delete the whole `write_snapshot()` function (from `def write_snapshot(board, data: pd.DataFrame, ref: pd.DataFrame, metadata: dict) -> None:` down to its last line, `description="CPF indicator metadata + selection + fetch report")`), along with one of the two blank lines around it.

3. Replace the whole of `cpf_sync/__init__.py` with:

   ```python
   """
   cpf_sync
   ========
   Vendored refresh-pipeline modules for the CPF Data360 sync job.

   These modules are extracted from ``cpf-api/src`` so the refresh can run as a
   standalone, scheduled Posit Connect Quarto job (see ``cpf-data360-sync.qmd``).

   Provenance / keep-in-sync note
   ------------------------------
     * ``data360_client`` / ``reference_client`` are **verbatim copies** of the
       cpf-api ``src`` modules of the same name (refresh-only there — nothing in the
       API imports them). Copy updates over 1:1.
     * ``selection`` / ``indicator_yaml`` load and parse the multi-theme selection
       (``themes.yaml`` + ``themes/<id>.yaml`` + ``schema/``). They are this repo's
       own; cpf-api's older ``indicator_yaml`` copy no longer matches.
     * ``reference`` is a **trimmed slice** of cpf-api ``src/data_inputs.py`` — only
       the FMR/SDMX reference parsing the refresh needs (``load_country_reference`` +
       ``_attach_classification_codes`` + helpers). The ``configure()`` globals and
       ``load_aggregation_exclusions`` stay in cpf-api (API-only).
     * ``pin_store`` is the write side of the pins (per-theme pins, the shared
       reference and the themes index); the read side stays in cpf-api.
     * ``pipeline`` started as cpf-api ``src/refresh.py``; it now refreshes one
       theme at a time and writes the themes index.

   The cross-repo contract is the **pin schema**, not this code: per theme
   ``cpf_observations_<id>`` (parquet) and ``cpf_metadata_<id>`` (json), the shared
   ``cpf_country_reference`` (parquet), and the ``cpf_themes`` index (json) that
   lists them — see README → "The pin contract".
   """
   ```

4. Delete the old fixture: `git rm tests/fixtures/enriched_planet.yaml`.

5. Check that nothing still names the removed pieces:

   Run: `grep -rn "write_snapshot\|OBS_PIN\b\|META_PIN\b\|parse_indicator_selection\|SECTOR_KEY_MAP\|enriched_planet\|load_indicator_document\|CPF_PILLAR" cpf_sync tests --include=*.py --include=*.yaml`
   Expected: no output. (`cpf-data360-sync.qmd` still uses them until Task 5.)

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -m pytest -q tests/test_pipeline.py`
Expected: `43 passed`.

Run: `python -m pytest -q`
Expected: `120 passed`.

- [ ] **Step 6: Commit**

```bash
git add -A cpf_sync tests
git commit -m "feat: refresh every theme in isolation and publish the themes index last"
```

---

### Task 5: One report section per theme in the Quarto job

**Files:**
- Rewrite: `cpf-data360-sync.qmd`

**Interfaces:**
- Consumes: everything `main()` uses (Task 4). The document is the scheduled entry point, so it repeats `main()`'s order: guard, selection, reference, themes, reference pin, index, raise.
- Produces: the rendered report. The render **fails** when `raise_for_failed_themes()` raises in the last cell, which comes after the healthy themes, the reference and the index are published.

- [ ] **Step 1: Rewrite the document**

Replace the whole of `cpf-data360-sync.qmd` with:

````markdown
---
title: "CPF Data360 data sync"
subtitle: "Refresh the per-theme benchmarking pins from Data360 + the FMR reference"
date: today
format:
  html:
    embed-resources: true
    toc: true
    toc-depth: 2
    df-print: paged
    code-fold: true
execute:
  echo: false      # this is a report, not a code walkthrough — hide code by default
  warning: true    # surface warnings in the rendered output
  error: false     # a hard error (bad index / FMR / reference or index write) FAILS
                   # the render → Connect emails the owner. A failing theme is
                   # isolated: the healthy themes are published first, then the
                   # last cell raises.
jupyter: python3
---

This document **is** the refresh job. For every theme listed in
`themes.yaml` in [cpf-indicator-selection](https://github.com/WB-DECIS/cpf-indicator-selection),
rendering it validates the theme's indicator list, pulls its indicators from the
[World Bank Data360 API](https://data360api.worldbank.org) and publishes the
theme's pins. It then publishes the country classification from the
[WB SDMX FMR](https://fmr.worldbank.org), shared by every theme, and last the
themes index that `cpf-api` reads at startup:

| Pin | Type | Contents |
|---|---|---|
| `cpf_observations_<theme>` | parquet | one theme's tidy indicator observations |
| `cpf_metadata_<theme>` | json | one theme's indicator metadata + selection + fetch report |
| `cpf_country_reference` | parquet | country → region / income-group reference |
| `cpf_themes` | json | the themes index: every theme's pin names, written last |

A theme whose list fails validation, or one of whose sectors ends up with no
indicator data, is **not** published: its previous pins and index entry stay as
they were, and the render fails at the end so Connect alerts the owner.

On Posit Connect this is scheduled to re-render on a cadence; each render
re-executes the code below, so the pins stay fresh. See `README.md` for
deployment and scheduling.

```{python}
#| label: setup
import os
from datetime import datetime, timezone

import pandas as pd
from dotenv import load_dotenv

# Load a local .env for `quarto render` on a workstation. On Connect there is no
# .env and the vars come from the content's environment, so this is a harmless
# no-op there. `override=False` (default) means real environment vars win.
load_dotenv()

from cpf_sync.pipeline import (
    build_index,
    build_session,
    check_partial_publish,
    make_fetch_progress,
    raise_for_failed_themes,
    resolve_indicator_limit,
    resolve_theme_filter,
    run_theme,
    select_themes,
)
from cpf_sync.reference import load_country_reference
from cpf_sync.reference_client import fetch_reference_payloads
from cpf_sync.pin_store import (
    PIN_PREFIX,
    REF_PIN,
    THEMES_PIN,
    get_board,
    read_index,
    write_index,
    write_reference,
)
from cpf_sync.selection import DEFAULT_SELECTION_REF, load_selection, raw_base_url

# Run configuration (all env-driven).
TIME_FROM = int(os.getenv("CPF_TIME_FROM", "2000"))
BOARD_TARGET = os.getenv("CPF_PINS_BOARD", "folder")
SELECTION_DIR = os.getenv("CPF_SELECTION_DIR") or None
SELECTION_REF = os.getenv("CPF_SELECTION_REF") or DEFAULT_SELECTION_REF  # ignored with a dir
MAX_INDICATORS = resolve_indicator_limit(os.getenv("CPF_MAX_INDICATORS"))  # local-testing cap
ONLY_THEMES = resolve_theme_filter(os.getenv("CPF_THEMES"))
PROGRESS_LOG = os.getenv("CPF_FETCH_PROGRESS_LOG")  # optional tail-able progress log

# Refuse a partial publish to Connect before fetching anything.
check_partial_publish(BOARD_TARGET, MAX_INDICATORS, ONLY_THEMES,
                      os.getenv("CPF_ALLOW_PARTIAL_PUBLISH"))

GENERATED_AT = datetime.now(timezone.utc).isoformat()
session = build_session()
board = get_board()


def html_table(df: pd.DataFrame) -> None:
    """Print a table as a raw HTML block, for use inside an `output: asis` cell."""
    print("\n```{=html}")
    print(df.to_html(index=False, border=0, na_rep="", classes="table table-sm"))
    print("```\n")
```

## Configuration

```{python}
#| label: tbl-config
pd.DataFrame(
    [
        ("Themes (CPF_THEMES)", ", ".join(ONLY_THEMES) if ONLY_THEMES else "all listed"),
        ("Earliest year (CPF_TIME_FROM)", TIME_FROM),
        ("Pins board (CPF_PINS_BOARD)", BOARD_TARGET),
        ("Max indicators per theme (CPF_MAX_INDICATORS)",
            MAX_INDICATORS if MAX_INDICATORS else "all (full refresh)"),
        ("Selection ref (CPF_SELECTION_REF)",
            "ignored (CPF_SELECTION_DIR is set)" if SELECTION_DIR else SELECTION_REF),
        ("Indicator selection source", SELECTION_DIR or raw_base_url(SELECTION_REF)),
        ("Pin prefix (CPF_PIN_PREFIX)", PIN_PREFIX or "none"),
        ("Reference pin", REF_PIN),
        ("Themes index pin", THEMES_PIN),
        ("Generated at (UTC)", GENERATED_AT),
    ],
    columns=["Setting", "Value"],
)
```

```{python}
#| output: asis
if MAX_INDICATORS or ONLY_THEMES:
    print("::: {.callout-important}")
    print("## PARTIAL RUN — this is NOT a full refresh\n")
    if MAX_INDICATORS:
        print(f"`CPF_MAX_INDICATORS={MAX_INDICATORS}` is set, so only the first "
              f"**{MAX_INDICATORS}** indicators of each theme are fetched. The pins "
              f"published by this run will contain a **subset** of indicators.\n")
    if ONLY_THEMES:
        print(f"`CPF_THEMES={','.join(ONLY_THEMES)}` is set, so only those themes are "
              f"refreshed. The others keep their previous pins and index entries.\n")
    if BOARD_TARGET == "connect":
        print("**Board target is `connect` — this run overwrites the published Connect pins "
              "(`CPF_ALLOW_PARTIAL_PUBLISH=1`).**")
    print(":::")
```

## Indicator selection

```{python}
#| label: selection
selection = load_selection(SELECTION_DIR, session=session, ref=SELECTION_REF)
entries = select_themes(selection.themes, ONLY_THEMES)
```

```{python}
#| label: tbl-themes
pd.DataFrame(
    [
        (order, t["id"], t["name"], t["file"], t in entries)
        for order, t in enumerate(selection.themes, start=1)
    ],
    columns=["Order", "Theme", "Name", "File", "Refreshed this run"],
)
```

## Country reference (FMR)

A failure here aborts the whole run — the reference is required to filter and
classify observations.

```{python}
#| label: reference
ref = load_country_reference(fetch_reference_payloads(session=session))
country_codes = set(ref["country_code"].dropna())
```

```{python}
#| output: asis
print(f"**{len(country_codes)}** classified reference countries "
      f"(region + income group).")
```

## Themes

Each theme is validated, fetched and published on its own. Within a theme, each
indicator is fetched independently; a single bad indicator is isolated and
reported rather than failing the theme — unless it leaves its sector with no
data.

```{python}
#| label: themes
#| output: false
progress = make_fetch_progress(PROGRESS_LOG)
results = [
    run_theme(entry, selection, ref, board, session=session, time_from=TIME_FROM,
              limit=MAX_INDICATORS, on_progress=progress)
    for entry in entries
]
```

```{python}
#| label: theme-reports
#| output: asis
for r in results:
    print(f"\n### {r.theme_name} (`{r.theme_id}`)\n")
    if r.ok:
        print(f"Published **{r.observations_pin}** and **{r.metadata_pin}**: "
              f"{r.n_rows} observation rows, {len(r.metadata['selection'])} of "
              f"{len(r.sel.selection)} indicators with data.\n")
    else:
        print("::: {.callout-warning}")
        print("## Not published — previous pins and index entry kept\n")
        print(f"{r.error}")
        print(":::\n")

    if r.sel is not None:
        sel_df = pd.DataFrame(r.sel.records)
        html_table(
            sel_df.groupby("sector", sort=False)["short_name"].count()
            .rename("n_indicators").reset_index()
        )
    if r.report:
        html_table(pd.DataFrame(r.report).reindex(
            columns=["short_name", "status", "n_rows", "n_countries", "error"]
        ))
        no_data = [x["short_name"] for x in r.report if x["status"] != "ok"]
        if no_data:
            print("Indicators with no usable data: "
                  + ", ".join(f"`{n}`" for n in no_data) + "\n")
```

## Publish shared pins

The reference is shared by every theme. The themes index is written **last**,
so `cpf-api` never sees an index naming pins this run has not finished writing.

```{python}
#| label: publish
reference_name = write_reference(board, ref)
index = build_index(read_index(board), selection.themes, results, reference_name,
                    datetime.now(timezone.utc).isoformat())
index_name = write_index(board, index)
```

```{python}
#| output: asis
print(f"Published **{reference_name}** and **{index_name}** to the "
      f"`{BOARD_TARGET}` board. The index lists: "
      + (", ".join(f"`{t['theme_id']}`" for t in index["themes"]) or "no themes") + ".")
```

## Summary

```{python}
#| label: tbl-summary
pd.DataFrame(
    [
        (
            r.theme_id,
            "published" if r.ok else "FAILED",
            r.n_rows,
            len(r.metadata["selection"]) if r.ok else 0,
            sum(x["status"] == "ok" for x in r.report),
            sum(x["status"] == "empty" for x in r.report),
            sum(x["status"] == "error" for x in r.report),
        )
        for r in results
    ],
    columns=["Theme", "Status", "Observation rows", "Active indicators",
             "Indicators OK", "Indicators empty", "Indicators errored"],
)
```

```{python}
#| label: fail-on-failed-themes
#| output: asis
# Last cell: the healthy themes are already published. If any theme failed,
# raise, which fails the render so Connect alerts the owner.
raise_for_failed_themes(results)
print("::: {.callout-note}")
print("Every refreshed theme was published. Pins refreshed successfully.")
print(":::")
```
````

- [ ] **Step 2: Render it against the fixture selection with a faked Data360 and FMR**

The render's Python cells import `cpf_sync` directly, so a `sitecustomize.py` on `PYTHONPATH` can patch the two network calls before the kernel runs any cell. Keep the harness **outside** the repository. Create `/tmp/fake-render/sitecustomize.py`:

```python
# Verification harness only: fakes Data360 and the FMR for a quarto render.
import os, sys
repo = os.environ.get("FAKE_RENDER_REPO")
if repo:
    sys.path.insert(0, repo)
    import pandas as pd
    import cpf_sync.pipeline as pipeline
    import cpf_sync.reference as reference
    import cpf_sync.reference_client as reference_client

    no_data = set(filter(None, os.environ.get("FAKE_NO_DATA", "").split(",")))

    def fetch(db, ind, time_from=None, session=None):
        if ind in no_data:
            return pd.DataFrame(columns=["REF_AREA", "TIME_PERIOD", "OBS_VALUE"])
        return pd.DataFrame([{"REF_AREA": c, "TIME_PERIOD": "2020", "OBS_VALUE": "1.0"}
                             for c in ("PER", "JOR")])

    ref = pd.DataFrame([
        {"country_code": "PER", "country_name": "Peru", "region_code": "LCN",
         "region": "Latin America & Caribbean", "income_group_code": "UMC",
         "income_group": "Upper middle income"},
        {"country_code": "JOR", "country_name": "Jordan", "region_code": "MEA",
         "region": "Middle East & North Africa", "income_group_code": "LMC",
         "income_group": "Lower middle income"},
    ])
    pipeline.fetch_indicator_observations = fetch
    reference_client.fetch_reference_payloads = lambda session=None: {}
    reference.load_country_reference = lambda payloads: ref
```

From the repository root (Quarto on `PATH`):

```bash
rm -rf data
PYTHONPATH=/tmp/fake-render FAKE_RENDER_REPO=$PWD \
  CPF_SELECTION_DIR=$PWD/tests/fixtures/selection CPF_PINS_BOARD=folder CPF_PINS_FOLDER=./data/pins \
  quarto render cpf-data360-sync.qmd; echo "exit=$?"; ls data/pins
```

Expected: `Output created: cpf-data360-sync.html`, `exit=0`, and

```
cpf_country_reference
cpf_metadata_infrastructure
cpf_metadata_planet
cpf_observations_infrastructure
cpf_observations_planet
cpf_themes
```

Open `cpf-data360-sync.html`. It should have sections "Planet (`planet`)" (Agriculture 2, Climate change 2, Water 1) and "Infrastructure (`infrastructure`)" (Energy 1, Water 1, ICT and digital 1), both published. The Summary should show two "published" rows, and the final note should read "Every refreshed theme was published."

(A sandbox without access to `cdnjs.cloudflare.com` logs a `ProxyConnectException` while `embed-resources` inlines require.js; the render still completes.)

- [ ] **Step 3: Render once more with one theme failing**

```bash
PYTHONPATH=/tmp/fake-render FAKE_RENDER_REPO=$PWD FAKE_NO_DATA=WB_WDI_EG_ELC_ACCS_ZS \
  CPF_SELECTION_DIR=$PWD/tests/fixtures/selection CPF_PINS_BOARD=folder CPF_PINS_FOLDER=./data/pins \
  quarto render cpf-data360-sync.qmd; echo "exit=$?"
python -c "import pins; i = pins.board_folder('data/pins').pin_read('cpf_themes'); print([(t['theme_id'], t['generated_at']) for t in i['themes']])"
```

Expected: the render stops in `Cell 13/13: 'fail-on-failed-themes'` with
`RuntimeError: Theme(s) not published; their previous pins and index entries are kept: infrastructure: ValueError: no indicator data for sector(s): ['Energy']`, then `exit=1`. The index still lists both themes: Planet has a new `generated_at`, and Infrastructure keeps the one from Step 2.

- [ ] **Step 4: Check the partial-publish guard and `CPF_THEMES`**

```bash
PYTHONPATH=/tmp/fake-render FAKE_RENDER_REPO=$PWD CPF_THEMES=planet \
  CPF_SELECTION_DIR=$PWD/tests/fixtures/selection CPF_PINS_BOARD=connect \
  quarto render cpf-data360-sync.qmd; echo "exit=$?"
```

Expected: `RuntimeError: Refusing to publish a PARTIAL run to the 'connect' board: CPF_MAX_INDICATORS or CPF_THEMES is set with CPF_PINS_BOARD=connect. Set CPF_ALLOW_PARTIAL_PUBLISH=1 to override.`, raised in the setup cell before any fetch or board access, then `exit=1`.

```bash
PYTHONPATH=/tmp/fake-render FAKE_RENDER_REPO=$PWD CPF_THEMES=infrastructure \
  CPF_SELECTION_DIR=$PWD/tests/fixtures/selection CPF_PINS_BOARD=folder CPF_PINS_FOLDER=./data/pins \
  quarto render cpf-data360-sync.qmd; echo "exit=$?"
python -c "import pins; i = pins.board_folder('data/pins').pin_read('cpf_themes'); print([(t['theme_id'], t['order']) for t in i['themes']])"
```

Expected: `exit=0` and `[('planet', 1), ('infrastructure', 2)]`. Planet keeps its entry from Step 3.

- [ ] **Step 5: Check the DEV settings**

A `dev_` prefix renames every pin, and a local checkout overrides `CPF_SELECTION_REF`:

```bash
rm -rf data
PYTHONPATH=/tmp/fake-render FAKE_RENDER_REPO=$PWD CPF_PIN_PREFIX=dev_ CPF_SELECTION_REF=DEV \
  CPF_SELECTION_DIR=$PWD/tests/fixtures/selection CPF_PINS_BOARD=folder CPF_PINS_FOLDER=./data/pins \
  quarto render cpf-data360-sync.qmd; echo "exit=$?"; ls data/pins
```

Expected: `exit=0` and

```
dev_cpf_country_reference
dev_cpf_metadata_infrastructure
dev_cpf_metadata_planet
dev_cpf_observations_infrastructure
dev_cpf_observations_planet
dev_cpf_themes
```

In the Configuration table, "Selection ref (CPF_SELECTION_REF)" reads `ignored (CPF_SELECTION_DIR is set)`, "Pin prefix (CPF_PIN_PREFIX)" reads `dev_`, and the reference and index pins are `dev_cpf_country_reference` and `dev_cpf_themes`.

Clean up: `rm -rf data .quarto cpf-data360-sync.html cpf-data360-sync.quarto_ipynb` (a failed render leaves the `.quarto_ipynb` behind, and it is not gitignored).

- [ ] **Step 6: Commit**

```bash
git add cpf-data360-sync.qmd
git commit -m "feat: render one report section per theme and fail the render when a theme is not published"
```

---

### Task 6: Documentation and manifest

**Files:**
- Modify: `README.md`
- Modify: `manifest.json` (regenerated)

**Interfaces:**
- Produces: the README runbook for the "sync → api, on Connect" seam (rollout steps 2 and 4, DEV first), the DEV and PROD contents with the branch workflow and this repository's one-time setup, and the settings and pin contract that `cpf-api`'s plan relies on.

- [ ] **Step 1: Update README.md**

Apply these replacements. Each "replace" quotes the current text exactly.

1. The opening paragraph under the title. Replace

   ````markdown
   The job is a single Quarto document — [`cpf-data360-sync.qmd`](cpf-data360-sync.qmd).
   Rendering it pulls the selected indicators from the **World Bank Data360 API** and
   the country classification from the **WB SDMX FMR**, then publishes three pins.
   On Connect the document is scheduled to re-render on a cadence; each render
   re-executes the code, so the pins stay fresh. It renders an HTML report of what
   it did (per-indicator fetch status, row counts, timestamp).
   ````

   with

   ````markdown
   The job is a single Quarto document — [`cpf-data360-sync.qmd`](cpf-data360-sync.qmd).
   Rendering it reads the themes listed in `cpf-indicator-selection`'s `themes.yaml`
   and, for each theme, validates its indicator list, pulls its indicators from the
   **World Bank Data360 API** and publishes the theme's two pins. It then publishes
   the country classification from the **WB SDMX FMR**, shared by every theme, and
   last the themes index `cpf-api` reads. On Connect the document is scheduled to
   re-render on a cadence; each render re-executes the code, so the pins stay fresh.
   It renders an HTML report of what it did (one section per theme: fetch status,
   row counts, timestamp).
   ````

2. The pin contract. Replace the whole section, from `## The pin contract (keep in sync with cpf-api)` down to the end of its `indicator_metadata` bullet:

   ````markdown
   ## The pin contract (keep in sync with cpf-api)

   The API and this job share **no code at runtime** — only a data contract. The job
   must publish exactly these three pins in these shapes (this is what
   `cpf-api`'s `read_snapshot` expects):

   | Pin | Type | Shape |
   |---|---|---|
   | `cpf_observations` | parquet | columns `sector, indicator, indicator_short, country_code, country, year, value, region_code, income_group_code` |
   | `cpf_country_reference` | parquet | columns `country_code, country_name, region_code, region, income_group_code, income_group` |
   | `cpf_metadata` | json | keys `indicator_metadata, selection, records, generated_at, pillar, n_countries_reference, fetch_report` |

   `selection` / `records` are intersected with the indicators that actually returned
   data, so observations, selection, and records stay mutually consistent.

   Inside `cpf_metadata`:

   - `records` rows — served verbatim by cpf-api's `GET /indicators` — carry
     `short_name, indicator_id, full_name, sector, direction, sub_category, label`.
     `indicator_id` is the Data360 indicator code (e.g. `WB_WDI_AG_YLD_CREL_KG`); the
     report links each indicator name to `data360.worldbank.org/en/int/indicator/<id>`.
   - `indicator_metadata` values carry `direction, sector, full_name, sub_category,
     label` — the fields the analysis layer computes with. It deliberately does **not**
     carry `indicator_id`, which is presentation-only and belongs on `records`.
   ````

   with a new selection-contract section followed by the new pin contract:

   ````markdown
   ## The selection contract (keep in sync with cpf-indicator-selection)

   The job reads, from a local checkout (`CPF_SELECTION_DIR`) or else straight off the
   branch of `cpf-indicator-selection` named by `CPF_SELECTION_REF` (`main` by default,
   `DEV` on the DEV content):

   - `themes.yaml` — the ordered index `{id, name, file}`; its order is the app's tab
     order, and listing a theme publishes it;
   - `themes/<id>.yaml` — one theme's `sectors`, each with a display `name` and its
     `indicators` (seven fields plus an optional boolean `sector_mean`, default `true`);
   - `schema/themes-index.schema.json` and `schema/theme.schema.json` — the JSON Schemas
     both files are validated against, read from the same place as the lists.

   On top of the schemas the job checks the rules a schema cannot express: theme ids
   unique in the index; within a file, `short_name`s unique and sector names unique
   ignoring case, spaces and underscores. A broken index fails the run; a broken
   theme file fails only that theme.

   ## The pin contract (keep in sync with cpf-api)

   The API and this job share **no code at runtime** — only a data contract. Per theme
   `<id>` the job publishes two pins, then the shared reference, then **last** the
   themes index, which `cpf-api` reads first (by the name in its `CPF_PIN_THEMES`):

   | Pin | Type | Shape |
   |---|---|---|
   | `cpf_observations_<id>` | parquet | columns `sector, indicator, indicator_short, country_code, country, year, value, region_code, income_group_code` |
   | `cpf_metadata_<id>` | json | keys `indicator_metadata, selection, records, generated_at, theme, n_countries_reference, fetch_report` |
   | `cpf_country_reference` | parquet | columns `country_code, country_name, region_code, region, income_group_code, income_group` |
   | `cpf_themes` | json | `{schema_version: 1, generated_at, reference_pin, themes: [{theme_id, theme_name, order, observations_pin, metadata_pin, generated_at}]}` |

   **Pin names follow the board.** pins-python accepts only `owner/name` on Connect
   and only bare names on a folder board. On Connect the job qualifies every bare
   name with its own account (`<sync-owner>/cpf_themes`, …); on a folder board the
   names stay bare. The index lists every name **exactly as written**, and `cpf-api`
   uses them verbatim.

   `CPF_PIN_PREFIX` (unset on PROD, `dev_` on DEV) is prepended to every derived and
   default name before that qualification, so the DEV content writes
   `<sync-owner>/dev_cpf_themes`, `dev_cpf_observations_<id>`, `dev_cpf_metadata_<id>`
   and `dev_cpf_country_reference`, and never overwrites a PROD pin. An explicit
   `CPF_PIN_THEMES` / `CPF_PIN_REFERENCE` value is used as given, without the prefix.

   In the index, `order` is the theme's 1-based position in `themes.yaml`, and each
   theme's `generated_at` is when that theme was last published. A theme this run
   did not publish — it failed, or `CPF_THEMES` skipped it — keeps its previous
   entry; a theme no longer listed in `themes.yaml` is dropped (delete its old pins
   by hand).

   `selection` / `records` are intersected with the indicators that actually returned
   data, so observations, selection, and records stay mutually consistent.

   Inside `cpf_metadata_<id>`:

   - `records` rows — served verbatim by cpf-api's `GET /indicators` — carry
     `short_name, indicator_id, full_name, sector, direction, sub_category, label`,
     **in list order** (sectors, then indicators, as in the theme file). The app takes
     its display order from them. `indicator_id` is the Data360 indicator code (e.g.
     `WB_WDI_AG_YLD_CREL_KG`); the report links each indicator name to
     `data360.worldbank.org/en/int/indicator/<id>`.
   - `indicator_metadata` values carry `direction, sector, full_name, sub_category,
     label, sector_mean` — the fields the analysis layer computes with.
     `sector_mean: false` keeps an indicator out of its sector's average. It
     deliberately does **not** carry `indicator_id`, which is presentation-only and
     belongs on `records`.
   ````

3. **Repository layout**. Replace

   ````
     indicator_yaml.py      # enriched-YAML loader    (verbatim from cpf-api/src)
     reference.py           # FMR/SDMX parsing + load_country_reference (trimmed data_inputs)
     pin_store.py           # get_board + write_snapshot (trimmed)
     pipeline.py            # the refresh functions (cpf-api/src/refresh.py, imports rewired)
   tests/                   # unit tests for cpf_sync/ (moved from cpf-api + reference coverage)
   ````

   with

   ````
     selection.py           # loads themes.yaml, theme files + schemas (local checkout or raw URL)
     indicator_yaml.py      # parse_theme: one theme file -> IndicatorSelection
     reference.py           # FMR/SDMX parsing + load_country_reference (trimmed data_inputs)
     pin_store.py           # get_board, pin names, per-theme / reference / index writes
     pipeline.py            # per-theme refresh, themes index, main()
   tests/                   # unit tests for cpf_sync/ (no network)
     fixtures/selection/    # a copy of the cpf-indicator-selection layout (2 themes + schemas)
   ````

4. **Local setup & dry-run**. Replace

   ````markdown
   # render to a LOCAL folder board (needs network to Data360 / FMR / GitHub).
   # Writes cpf_observations / cpf_country_reference / cpf_metadata under ./data/pins/.
   CPF_PINS_BOARD=folder CPF_PINS_FOLDER=./data/pins quarto render cpf-data360-sync.qmd
   ```

   The full fetch (~all indicators) is slow. For a fast local smoke test, cap the
   run with `CPF_MAX_INDICATORS` — this writes a **partial** pin set (fine for the
   local folder board; the report flags it, and publishing a partial set to the
   `connect` board is refused unless `CPF_ALLOW_PARTIAL_PUBLISH=1`):

   ```bash
   # Fetch only the first 5 indicators (writes PARTIAL pins to ./data/pins).
   CPF_MAX_INDICATORS=5 CPF_PINS_BOARD=folder quarto render cpf-data360-sync.qmd
   ```
   ````

   with

   ````markdown
   # render to a LOCAL folder board (needs network to Data360 / FMR / GitHub).
   # Writes cpf_observations_<id> / cpf_metadata_<id> per theme, then
   # cpf_country_reference and cpf_themes, under ./data/pins/.
   CPF_PINS_BOARD=folder CPF_PINS_FOLDER=./data/pins quarto render cpf-data360-sync.qmd

   # the same against a LOCAL cpf-indicator-selection checkout instead of its main
   # branch — e.g. one whose themes.yaml lists a draft theme (the local chain)
   CPF_SELECTION_DIR=../cpf-indicator-selection CPF_PINS_BOARD=folder \
     CPF_PINS_FOLDER=./data/pins quarto render cpf-data360-sync.qmd
   ```

   The full fetch (~all indicators of every theme) is slow. For a fast local smoke
   test, cap each theme with `CPF_MAX_INDICATORS`, or refresh only some themes with
   `CPF_THEMES` — both write a **partial** pin set (fine for the local folder board;
   the report flags it, and publishing a partial run to the `connect` board is
   refused unless `CPF_ALLOW_PARTIAL_PUBLISH=1`):

   ```bash
   # Fetch only the first 5 indicators of each theme (writes PARTIAL pins to ./data/pins).
   CPF_MAX_INDICATORS=5 CPF_PINS_BOARD=folder quarto render cpf-data360-sync.qmd

   # Refresh only Infrastructure; Planet keeps its previous pins and index entry.
   CPF_THEMES=infrastructure CPF_PINS_BOARD=folder quarto render cpf-data360-sync.qmd
   ```
   ````

5. **Contract check against cpf-api**. Replace

   ````markdown
   ```bash
   # in the cpf-api repo, against ../cpf-data360-sync/data/pins
   CPF_PINS_BOARD=folder CPF_PINS_FOLDER=../cpf-data360-sync/data/pins uvicorn main:app
   # then: GET http://127.0.0.1:8000/get_data?country=JOR  → 200
   ```
   ````

   with

   ````markdown
   ```bash
   # in the cpf-api repo, against ../cpf-data360-sync/data/pins (bare names on a folder board)
   CPF_PINS_BOARD=folder CPF_PINS_FOLDER=../cpf-data360-sync/data/pins \
     CPF_PIN_THEMES=cpf_themes uvicorn main:app
   # then: GET http://127.0.0.1:8000/themes                             → one entry per theme
   #       GET http://127.0.0.1:8000/get_data?country=JOR&theme=planet  → 200
   ```
   ````

6. **Content environment variables**. Replace

   ````markdown
   | `CPF_PINS_BOARD` | `connect` | switches `pin_write` to the Connect board |
   | `CPF_PILLAR` | `planet` | *(optional)* pillar to refresh |
   | `CPF_TIME_FROM` | `2000` | *(optional)* earliest year to fetch |
   ````

   with

   ````markdown
   | `CPF_PINS_BOARD` | `connect` | switches `pin_write` to the Connect board |
   | `CPF_TIME_FROM` | `2000` | *(optional)* earliest year to fetch |

   **Unset `CPF_PILLAR`, `CPF_PIN_OBSERVATIONS` and `CPF_PIN_METADATA`** if an older
   deployment set them. The job no longer reads them, and the last two cannot name
   per-theme pins. Leave `CPF_THEMES` and `CPF_MAX_INDICATORS` unset on the scheduled
   content: the scheduled run refreshes every listed theme.

   The DEV content also sets `CPF_SELECTION_REF=DEV` and `CPF_PIN_PREFIX=dev_`; see
   [DEV and PROD](#dev-and-prod).
   ````

7. **Let cpf-api read these pins**. Replace the whole subsection:

   ````markdown
   ### Let cpf-api read these pins

   Because this job owns the pins under **its** content identity, the API (a
   different identity) must:

   1. **Be granted viewer access** to the three pins in Connect (manage access on
      each pin like any other content item).
   2. **Read them by qualified name** — set these env vars on the *cpf-api* content
      (no cpf-api code change; the API already honors them):

      ```
      CPF_PIN_OBSERVATIONS = <sync-owner>/cpf_observations
      CPF_PIN_REFERENCE    = <sync-owner>/cpf_country_reference
      CPF_PIN_METADATA     = <sync-owner>/cpf_metadata
      ```

      where `<sync-owner>` is the username that published this job.
   ````

   with

   ````markdown
   ### Let cpf-api read these pins

   This job owns the pins under **its** content identity (`<sync-owner>`, the
   username that published it), and Connect creates each new pin visible to its
   owner only. The API, a different identity, therefore needs:

   1. **Viewer access to every pin it reads** — manage access on each pin like any
      other content item. Until a theme's two pins are granted, the API logs an
      ERROR and leaves that theme out of `/themes`. `dev-cpf-api` needs the same
      grants on the `dev_*` pins the DEV content writes.
   2. **The index name** — one env var on each API content; every other pin name
      comes from the index, exactly as this job wrote it:

      ```
      CPF_PIN_THEMES = <sync-owner>/cpf_themes        # cpf-api (PROD)
      CPF_PIN_THEMES = <sync-owner>/dev_cpf_themes    # dev-cpf-api (DEV)
      ```

      Remove `CPF_LEGACY_PINS` (and the legacy `CPF_PIN_OBSERVATIONS` /
      `CPF_PIN_METADATA`) from the API content at the same time, then restart it.

   **First multi-theme render** (design rollout step 2): on the DEV chain first, then
   promoted.

   1. **DEV.** Merge this change into `DEV`; the DEV content redeploys (set up as in
      [One-time setup](#one-time-setup)). Render it and check the report: every theme
      published under a `dev_` name.
   2. Grant `dev-cpf-api` viewer access to `dev_cpf_themes`,
      `dev_cpf_observations_planet`, `dev_cpf_metadata_planet` and
      `dev_cpf_country_reference`.
   3. On `dev-cpf-api` set `CPF_PIN_THEMES=<sync-owner>/dev_cpf_themes`, remove
      `CPF_LEGACY_PINS`, restart. `GET /themes` should list Planet; check the DEV app.
   4. **PROD**, only once DEV checks out. Merge the PR `DEV` → `main`; the PROD
      content redeploys. On it unset `CPF_PILLAR`, `CPF_PIN_OBSERVATIONS` and
      `CPF_PIN_METADATA`; render it. Grant `cpf-api` viewer access to `cpf_themes`,
      `cpf_observations_planet`, `cpf_metadata_planet` (and `cpf_country_reference`,
      if not already granted). On `cpf-api` set
      `CPF_PIN_THEMES=<sync-owner>/cpf_themes`, remove `CPF_LEGACY_PINS`, restart.

   **Adding a theme** (rollout step 4, and every theme after it): list the theme in
   `themes.yaml` on the `DEV` branch of `cpf-indicator-selection` only (with its file
   and `CODEOWNERS` line). Render the DEV content (or wait for its schedule), grant
   `dev-cpf-api` viewer access to `dev_cpf_observations_<id>` and
   `dev_cpf_metadata_<id>`, restart `dev-cpf-api`, then the DEV app, and check the
   theme there. Then promote the selection change (`DEV` → `main`), render the PROD
   content, grant `cpf-api` viewer access to `cpf_observations_<id>` and
   `cpf_metadata_<id>`, and restart the API, then the app.
   ````

8. **Schedule**. Replace

   ````markdown
   Scheduling is configured in the Connect dashboard, **not** in the `.qmd`. On the
   content's **Schedule** panel, pick a cadence (e.g. weekly). Each scheduled render
   re-executes the code and republishes the pins. Connect emails the owner and
   collaborators if a render **fails** — which happens on any hard error (bad YAML,
   FMR down, pin-write failure). Per-indicator fetch failures are isolated and shown
   as warnings in the report; they do not fail the run.
   ````

   with

   ````markdown
   Scheduling is configured in the Connect dashboard, **not** in the `.qmd`. On the
   content's **Schedule** panel, pick a cadence (e.g. weekly). Each scheduled render
   re-executes the code and republishes the pins. Connect emails the owner and
   collaborators if a render **fails** — which happens on any hard error (bad
   `themes.yaml`, FMR down, reference or index write failure) and when any theme was
   not published. A theme is not published if its file fails validation or one of
   its sectors ends up with no indicator data; the healthy themes are still
   published, the failed one keeps its previous pins and index entry, and the last
   cell of the report raises. Per-indicator fetch failures that leave their sector
   with some data are shown as warnings in the report; they do not fail the run.
   ````

9. **Environment variables (full reference)**. Replace these table rows

   ````markdown
   | `CPF_INDICATOR_YAML` | *(unset → GitHub)* | local enriched-YAML path; else fetched from `WB-DECIS/cpf-indicator-selection` |
   | `CPF_PILLAR` | `planet` | pillar to refresh |
   | `CPF_TIME_FROM` | `2000` | earliest observation year |
   | `CPF_MAX_INDICATORS` | *(unset → all)* | cap the run to the first N indicators for local testing; a set value publishes a **partial** pin set (report shows a warning) |
   | `CPF_FETCH_PROGRESS_LOG` | *(unset)* | optional file path; also append per-indicator fetch progress here so a `tail -f` can watch a full render live (local testing) |
   | `CPF_ALLOW_PARTIAL_PUBLISH` | *(unset)* | set to `1` to allow a limited run (`CPF_MAX_INDICATORS`) to publish to the `connect` board |
   | `CPF_PINS_BOARD` | `folder` | `folder` (local) or `connect` |
   | `CPF_PINS_FOLDER` | `data/pins` | local board directory (folder mode) |
   | `CPF_PIN_OBSERVATIONS` | `cpf_observations` | observations pin name |
   | `CPF_PIN_REFERENCE` | `cpf_country_reference` | reference pin name |
   | `CPF_PIN_METADATA` | `cpf_metadata` | metadata pin name |
   ````

   with

   ````markdown
   | `CPF_SELECTION_DIR` | *(unset → GitHub)* | local `cpf-indicator-selection` checkout; else `themes.yaml`, the theme files and `schema/` are fetched from the branch `CPF_SELECTION_REF` names |
   | `CPF_SELECTION_REF` | `main` | branch of `cpf-indicator-selection` to read (`DEV` on the DEV content); ignored when `CPF_SELECTION_DIR` is set |
   | `CPF_THEMES` | *(unset → all)* | comma-separated theme ids to refresh; skipped themes keep their previous index entries |
   | `CPF_TIME_FROM` | `2000` | earliest observation year |
   | `CPF_MAX_INDICATORS` | *(unset → all)* | cap each theme to its first N indicators for local testing; a set value publishes a **partial** pin set (report shows a warning) |
   | `CPF_FETCH_PROGRESS_LOG` | *(unset)* | optional file path; also append per-indicator fetch progress here so a `tail -f` can watch a full render live (local testing) |
   | `CPF_ALLOW_PARTIAL_PUBLISH` | *(unset)* | set to `1` to allow a limited run (`CPF_THEMES` or `CPF_MAX_INDICATORS`) to publish to the `connect` board |
   | `CPF_PINS_BOARD` | `folder` | `folder` (local) or `connect` |
   | `CPF_PINS_FOLDER` | `data/pins` | local board directory (folder mode) |
   | `CPF_PIN_PREFIX` | *(unset → none)* | prepended to every derived and default pin name before owner qualification (`dev_` on the DEV content); must match `^[a-z0-9_]*$` |
   | `CPF_PIN_REFERENCE` | `<prefix>cpf_country_reference` | reference pin name (qualified with the job's account on Connect); an explicit value is used as given, without the prefix |
   | `CPF_PIN_THEMES` | `<prefix>cpf_themes` | themes index pin name (qualified with the job's account on Connect); an explicit value is used as given, without the prefix |
   ````

10. **DEV and PROD** (new section). Insert directly before `## Deploy to Posit Connect`:

    ````markdown
    ## DEV and PROD

    Every breaking change is tested on a DEV chain before PROD. The four repositories
    (`cpf-indicator-selection`, `cpf-data360-sync`, `cpf-api`, `cpf-report`) each have
    a `DEV` branch and `main`, and this job runs as two git-backed Connect contents:

    | | DEV | PROD |
    |---|---|---|
    | Tracks branch | `DEV` | `main` |
    | `CPF_SELECTION_REF` | `DEV` | unset (= `main`) |
    | `CPF_PIN_PREFIX` | `dev_` | unset (no prefix) |
    | Writes (owner-qualified on Connect) | `dev_cpf_themes`, `dev_cpf_observations_<id>`, `dev_cpf_metadata_<id>`, `dev_cpf_country_reference` | `cpf_themes`, `cpf_observations_<id>`, `cpf_metadata_<id>`, `cpf_country_reference` |
    | Read by | `dev-cpf-api`, with `CPF_PIN_THEMES=<sync-owner>/dev_cpf_themes` | `cpf-api`, with `CPF_PIN_THEMES=<sync-owner>/cpf_themes` |

    The other [content environment variables](#content-environment-variables) are the
    same on both. Leave `CPF_PIN_THEMES` and `CPF_PIN_REFERENCE` unset on both: an
    explicit value is used as given, without the prefix. The partial-publish guard is
    unchanged, so the DEV content runs full renders too. The API needs no code change
    for DEV: it reads pin names verbatim from the index, so only its `CPF_PIN_THEMES`
    differs.

    ### Branch workflow

    Feature branch from `DEV` → PR into `DEV` (CI green) → Connect redeploys the DEV
    content (git-backed, tracks `DEV`) → check the DEV chain → PR `DEV` → `main` → the
    PROD content redeploys. Hotfixes: branch from `main`, PR into `main`, then merge
    `main` back into `DEV`. `manifest.json` is regenerated on the feature branch and
    travels with the PRs. Do not deploy to PROD before the change is checked on DEV.

    ### One-time setup

    1. Create `DEV` from `main`.
    2. Protect `DEV` and `main`: PRs required, CI required where it exists; CODEOWNERS
       review on both.
    3. On Connect, create the DEV content (**Import from Git**, branch `DEV`) and set
       `CPF_PINS_BOARD=connect`, `CPF_SELECTION_REF=DEV` and `CPF_PIN_PREFIX=dev_` on
       it. The PROD content keeps tracking `main`. **Do not schedule or render it yet.**
       A build without `CPF_PIN_PREFIX` support ignores the prefix and overwrites the
       PROD pins. Wait until that support is merged into `DEV` and the content has
       redeployed from that commit. Make the first render a manual "Render now", then
       check in Connect that only `dev_*` pins have a new version before adding a
       schedule.
    4. After the first DEV render, grant `dev-cpf-api` viewer access to the `dev_*`
       pins (manual, as for PROD; see
       [Let cpf-api read these pins](#let-cpf-api-read-these-pins)).
    ````

Leave the "Where this fits" diagram (`indicator-selection.yaml`, `3 pins`) as it is. It mirrors `cpf-report/README.md` and is updated in all four repositories in rollout step 6.

Check: `grep -n "CPF_INDICATOR_YAML\|write_snapshot\|three pins\|pillar" README.md` returns nothing, and `grep -n "CPF_PILLAR" README.md` returns only the two "unset" instructions (content variables, and the PROD step of the first multi-theme render).

- [ ] **Step 2: Run the suite one last time**

Run: `python -m pytest -q`
Expected: `120 passed`.

- [ ] **Step 3: Commit the docs**

```bash
git add README.md
git commit -m "docs: document the selection and per-theme pin contracts, settings, DEV and PROD, and access runbook"
```

- [ ] **Step 4: Regenerate the manifest**

On the machine that deploys (the committed manifest records Python 3.11.9 and Quarto 1.10.18; Connect must offer a matching Python), from the repository root, with no `cpf-data360-sync.quarto_ipynb`, `data/` or `.quarto/` left from a render:

```bash
rsconnect write-manifest quarto . --overwrite \
  -x .env -x data -x .pytest_cache -x fetch-progress.log \
  -x cpf_sync/__pycache__ -x tests/__pycache__
```

Check `manifest.json`. `files` should now include `cpf_sync/selection.py`, `tests/conftest.py`, `tests/test_selection.py`, `tests/test_pin_store.py` and the five files under `tests/fixtures/selection/`. It should no longer list `tests/fixtures/enriched_planet.yaml`, and `requirements.txt`'s checksum should have changed (for `jsonschema`). Every listed path must be tracked: `git ls-files` must show each one. Then:

```bash
git add manifest.json
git commit -m "docs: update manifest"
```

Do not deploy. Deployment is rollout step 2, below.

---

## After the tasks

- **Rollout step 2** (spec → Rollout; runbook in README → "Let cpf-api read these pins"). It runs on the DEV chain first, is checked there, and only then is promoted. Prerequisites: README → "One-time setup" is done; step 0 is merged into the selection repository's `DEV` branch (and, for the promotion, into `main`), so `themes.yaml`, `themes/planet.yaml` and `schema/` are there, with Planet's four sector names unchanged; and step 1 is live on the matching API (`dev-cpf-api`, then `cpf-api`, each with `CPF_LEGACY_PINS=1`). Before relying on the fixture schemas, compare them with the selection repository's `schema/*.json` (Global Constraints → Schema files).
  1. **DEV.** Merge this plan's PR into `DEV`; the DEV content redeploys. Check its variables: `CPF_SELECTION_REF=DEV`, `CPF_PIN_PREFIX=dev_`, and `CPF_THEMES` / `CPF_MAX_INDICATORS` unset. Render it. The report should show Planet published and the index listing `<sync-owner>/dev_cpf_observations_planet`, etc.
  2. Grant `dev-cpf-api` viewer access to `dev_cpf_themes`, `dev_cpf_observations_planet`, `dev_cpf_metadata_planet` and `dev_cpf_country_reference`.
  3. On `dev-cpf-api`, set `CPF_PIN_THEMES=<sync-owner>/dev_cpf_themes`, remove `CPF_LEGACY_PINS`, and restart. `GET /themes` should return one Planet entry. Check the DEV app.
  4. **Promotion**, only once DEV is checked. Merge the PR `DEV` → `main`; the PROD content redeploys. On it, unset `CPF_PILLAR`, `CPF_PIN_OBSERVATIONS` and `CPF_PIN_METADATA`, leave `CPF_SELECTION_REF`, `CPF_PIN_PREFIX`, `CPF_THEMES` and `CPF_MAX_INDICATORS` unset, and render. Grant `cpf-api` viewer access to `cpf_themes`, `cpf_observations_planet` and `cpf_metadata_planet` (and `cpf_country_reference`, if it is not already granted). On `cpf-api`, set `CPF_PIN_THEMES=<sync-owner>/cpf_themes`, remove `CPF_LEGACY_PINS`, and restart. `GET /themes` should return one Planet entry.
  The legacy `cpf_observations` / `cpf_metadata` pins are no longer written. They stay on the board, unchanged, until the cleanup in step 6.
- **Rollout step 4** (Infrastructure, and every theme after it): the theme is listed in `themes.yaml` on the selection repository's `DEV` branch only, checked in the DEV app, then promoted (README → "Adding a theme").
- **The local chain** (spec → Verification, before step 3). Optional, for offline work; the DEV chain is the check before PROD. Check out `cpf-indicator-selection` next to this repository, and add the three-indicator Infrastructure draft to its `themes.yaml` (`id: infrastructure`, `file: themes/infrastructure.yaml`, the file being the shared Infrastructure fixture). Confirm the three Data360 ids (`WB_WDI_EG_ELC_ACCS_ZS`, `WB_WDI_SH_H2O_SMDW_ZS`, `WB_WDI_IT_NET_USER_ZS` in `WB_WDI`) against the Data360 metadata endpoint first. Then:

  ```bash
  CPF_SELECTION_DIR=../cpf-indicator-selection CPF_PINS_BOARD=folder CPF_PINS_FOLDER=./data/pins \
    quarto render cpf-data360-sync.qmd
  ```

  This needs network access to Data360, the FMR and (for the HTML) the CDN. Expect both theme sections published and `data/pins/cpf_themes` listing `planet` (order 1) and `infrastructure` (order 2) with bare names.
- **How cpf-api reads it.** Against the local chain, run it on this folder board with the bare index name:

  ```bash
  CPF_PINS_BOARD=folder CPF_PINS_FOLDER=../cpf-data360-sync/data/pins CPF_PIN_THEMES=cpf_themes uvicorn main:app
  ```

  On Connect, set `CPF_PIN_THEMES=<sync-owner>/dev_cpf_themes` on `dev-cpf-api` and `CPF_PIN_THEMES=<sync-owner>/cpf_themes` on `cpf-api`. The API reads the index and then every pin under the name the index lists, verbatim. It never builds a name itself. A theme whose pins it cannot read (for example, access not yet granted) is logged at ERROR and left out of `/themes`.
- **Known follow-ups:**
  - A theme whose observations pin is written but whose metadata write then fails is reported as failed and keeps its old index entry. The API would still read the new observations under the same name with the old metadata. Writing to versioned pin names would close this gap; for now the failed render alerts the owner.
  - `cpf-api` still carries its own copy of the old `indicator_yaml.py` (refresh-only there). It no longer matches this repository's `parse_theme()` and can be deleted in the API's cleanup.
  - The "Where this fits" diagram and its mirrors in the other repositories: rollout step 6.
  - Sync runtime grows with the total number of indicators across themes, because fetches still run one after another (spec → "Revisit as the system grows").
