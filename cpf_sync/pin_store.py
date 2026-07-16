"""
pin_store.py
============
Layer 1 – storage seam backed by the ``pins`` library (write side).

The refresh job publishes three pins; the cpf-api reads them at startup:

  * ``cpf_observations``       – tidy indicator observations (parquet)
  * ``cpf_country_reference``  – country reference table (parquet)
  * ``cpf_metadata``           – indicator_metadata + selection + records +
                                 fetch_report + provenance (json)

Board selection is by environment variable so the same code path serves local
development and Posit Connect:

  * ``CPF_PINS_BOARD=folder`` (default) → ``pins.board_folder(CPF_PINS_FOLDER)``
    (default folder ``data/pins``) — a local board, no server needed.
  * ``CPF_PINS_BOARD=connect``          → ``pins.board_connect()`` — reads
    ``CONNECT_SERVER`` + ``CONNECT_API_KEY`` from the environment (Posit Connect
    auto-injects both into deployed content at run time).

Trimmed slice of cpf-api ``src/pin_store.py`` — only ``get_board`` +
``write_snapshot`` (the sync job is a writer). The read side (``read_snapshot`` /
``Snapshot``) lives in cpf-api.

Pin names are individually overridable so a scheduled Connect job can publish
under a qualified ``owner/pin`` namespace that the API reads:
``CPF_PIN_OBSERVATIONS`` / ``CPF_PIN_REFERENCE`` / ``CPF_PIN_METADATA``.
"""
from __future__ import annotations

import os

import pandas as pd

OBS_PIN = os.getenv("CPF_PIN_OBSERVATIONS", "cpf_observations")
REF_PIN = os.getenv("CPF_PIN_REFERENCE", "cpf_country_reference")
META_PIN = os.getenv("CPF_PIN_METADATA", "cpf_metadata")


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
