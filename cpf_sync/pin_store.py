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
