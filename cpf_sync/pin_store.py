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
                                 every pin name exactly as written, with the
                                 version holding this run's content, and cpf-api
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
from dataclasses import dataclass

import pandas as pd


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


@dataclass(frozen=True)
class WrittenPin:
    """A pin as written: its name, and the version that holds the content written."""

    name: str
    version: str


def _write(board, x, name: str, type: str, description: str) -> WrittenPin:
    """
    ``pin_write`` ``x`` as ``name``. When the content is unchanged, pins stores no
    new version and returns the latest one, so the version always exists.
    """
    meta = board.pin_write(x, name, type=type, description=description)
    return WrittenPin(name, meta.version.version)


def get_board():
    """Return the configured pins board (local folder by default)."""
    import pins

    if os.getenv("CPF_PINS_BOARD", "folder") == "connect":
        return pins.board_connect()  # reads CONNECT_SERVER + CONNECT_API_KEY
    folder = os.getenv("CPF_PINS_FOLDER", "data/pins")
    os.makedirs(folder, exist_ok=True)
    return pins.board_folder(folder)


def qualify_pin_name(board, name: str) -> str:
    """The name to write ``name`` under on ``board`` (``owner/name`` on Connect)."""
    from pins.boards import BoardRsConnect

    if "/" in name or not isinstance(board, BoardRsConnect):
        return name
    return f"{board.user_name}/{name}"


def write_theme(board, theme_id: str, data: pd.DataFrame, metadata: dict,
                prefix: str = PIN_PREFIX) -> tuple[WrittenPin, WrittenPin]:
    """
    Publish one theme's two pins; returns ``(observations, metadata)`` as written.

    The two writes are independent, not atomic: if the second fails, the
    observations pin already holds a new version. The index still names the
    previous versions, so cpf-api keeps reading a matching pair (README →
    "The pin contract").
    """
    obs_name = qualify_pin_name(board, prefix + OBS_PIN_PREFIX + theme_id)
    meta_name = qualify_pin_name(board, prefix + META_PIN_PREFIX + theme_id)
    obs = _write(board, data, obs_name, "parquet",
                 f"CPF tidy indicator observations (Data360), theme {theme_id}")
    meta = _write(board, metadata, meta_name, "json",
                  f"CPF indicator metadata + selection + fetch report, theme {theme_id}")
    return obs, meta


def write_reference(board, ref: pd.DataFrame, name: str = REF_PIN) -> WrittenPin:
    """Publish the shared country reference; returns its name and version."""
    return _write(board, ref, qualify_pin_name(board, name), "parquet",
                  "CPF country classification reference (FMR)")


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
