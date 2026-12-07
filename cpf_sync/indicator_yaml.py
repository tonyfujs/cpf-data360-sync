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
            dimensions:              # optional: the Data360 series to keep
              UNIT_MEASURE: PT_GDP
            most_recent: true        # optional, default false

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
                                  #                label, sector_mean, most_recent}
    fetch_specs: list[dict]       # [{short_name, dataset_id, indicator_id,
                                  #   dimensions, most_recent}]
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
                "most_recent": entry.get("most_recent", False),
            }
            fetch_specs.append({
                "short_name": short,
                "dataset_id": entry["dataset_id"],
                "indicator_id": entry["indicator_id"],
                "dimensions": entry.get("dimensions", {}),
                "most_recent": entry.get("most_recent", False),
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
