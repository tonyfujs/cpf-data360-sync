"""
indicator_yaml.py
=================
Layer 1 – load the *enriched* indicator-selection YAML.

This is the single source of indicator metadata for the Data360 backend. It
replaces the former ``inputs/indicator_catalogue.csv`` catalogue plus the
``indicators.yaml`` selection file (and the ``build_indicator_metadata`` /
``load_indicator_selection`` helpers in ``data_inputs.py``).

Enriched YAML shape (see ``scripts/generate_enriched_yaml.py``)::

    planet:
      agriculture:                 # 2nd-level key -> sector
        - short_name: cereal_yield
          dataset_id: WB_WDI       # Data360 DATABASE_ID
          indicator_id: WB_WDI_AG_YLD_CREL_KG
          full_name: Cereal yield (kg per hectare)
          group: Production        # -> pipeline sub_category
          direction: higher_is_better
          label: Cereal yield

``parse_indicator_selection`` turns one pillar of that document into the four
structures the rest of the app consumes.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from cpf_sync.selection import validate

RAW_URL = (
    "https://raw.githubusercontent.com/WB-DECIS/"
    "cpf-indicator-selection/main/indicator-selection.yaml"
)

# 2nd-level nesting key -> sector string used throughout the pipeline.
# NB: "Climate change" is lower-case "change" to match the existing sector
# strings (and tests) in the codebase.
SECTOR_KEY_MAP = {
    "agriculture": "Agriculture",
    "climate_change": "Climate change",
    "environment": "Environment",
    "water": "Water",
}

_VALID_DIRECTIONS = {"higher_is_better", "lower_is_better"}
_REQUIRED_KEYS = {
    "short_name", "dataset_id", "indicator_id",
    "full_name", "group", "direction", "label",
}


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


def load_enriched_yaml(path: str | Path) -> dict:
    """Read and parse an enriched YAML file from disk."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def fetch_enriched_yaml_from_github(raw_url: str = RAW_URL, session=None) -> dict:
    """Fetch and parse the enriched YAML from its GitHub raw URL."""
    import requests

    sess = session or requests.Session()
    resp = sess.get(raw_url, timeout=30)
    resp.raise_for_status()
    return yaml.safe_load(resp.text)


def parse_indicator_selection(doc: dict, pillar: str = "planet") -> IndicatorSelection:
    """
    Turn one pillar of the enriched YAML into an :class:`IndicatorSelection`.

    Raises ``ValueError`` for a missing pillar, an unknown sector key, a missing
    required field, a bad ``direction``, or a duplicate ``short_name``.
    """
    if not isinstance(doc, dict) or pillar not in doc:
        raise ValueError(f"pillar {pillar!r} not found in indicator YAML")

    sectors = doc[pillar] or {}
    selection: list[str] = []
    metadata: dict[str, dict] = {}
    fetch_specs: list[dict] = []
    records: list[dict] = []

    for sector_key, entries in sectors.items():
        if sector_key not in SECTOR_KEY_MAP:
            raise ValueError(
                f"unknown sector key {sector_key!r} under pillar {pillar!r}; "
                f"expected one of {sorted(SECTOR_KEY_MAP)}"
            )
        sector = SECTOR_KEY_MAP[sector_key]

        for entry in entries or []:
            missing = _REQUIRED_KEYS - set(entry)
            if missing:
                raise ValueError(
                    f"indicator entry {entry.get('short_name', entry)!r} in "
                    f"{sector_key!r} is missing keys: {sorted(missing)}"
                )
            short = entry["short_name"]
            if short in metadata:
                raise ValueError(f"duplicate short_name {short!r} in indicator YAML")
            direction = entry["direction"]
            if direction not in _VALID_DIRECTIONS:
                raise ValueError(
                    f"indicator {short!r} has invalid direction {direction!r}; "
                    f"expected one of {sorted(_VALID_DIRECTIONS)}"
                )

            metadata[short] = {
                "direction": direction,
                "sector": sector,
                "full_name": entry["full_name"],
                "sub_category": entry["group"],
                "label": entry["label"],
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
                "direction": direction,
                "sub_category": entry["group"],
                "label": entry["label"],
            })
            selection.append(short)

    if not selection:
        raise ValueError(f"no indicators found under pillar {pillar!r}")

    return IndicatorSelection(
        selection=selection,
        metadata=metadata,
        fetch_specs=fetch_specs,
        records=records,
    )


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
