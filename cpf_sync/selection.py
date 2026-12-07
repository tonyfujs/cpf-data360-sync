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

Every path read, including each ``file`` the index lists, must stay inside the
selection root. A theme whose ``file`` does not fails when read, like a missing
file.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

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


def check_relative_path(rel: str) -> str:
    """
    Return ``rel`` if it is a ``/``-separated path relative to the selection
    root with no ``..`` part; raise ``ValueError`` otherwise (absolute paths,
    drive letters and backslashes included).
    """
    path = PurePosixPath(rel)
    if path.is_absolute() or PureWindowsPath(rel).drive or "\\" in rel or ".." in path.parts:
        raise ValueError(f"selection path {rel!r} must be relative to the selection root, "
                         "with '/' separators and no '..'")
    return rel


def selection_reader(selection_dir: str | Path | None = None, session=None,
                     ref: str = DEFAULT_SELECTION_REF) -> Callable[[str], str]:
    """Return ``read(relative_path) -> text`` over a local checkout or branch ``ref``."""
    if selection_dir:
        root = Path(selection_dir).resolve()

        def read_local(rel: str) -> str:
            path = (root / check_relative_path(rel)).resolve()
            if not path.is_relative_to(root):   # a symlink leading out of the checkout
                raise ValueError(f"selection path {rel!r} resolves outside the selection root")
            return path.read_text(encoding="utf-8")

        return read_local

    import requests

    sess = session or requests.Session()
    base_url = raw_base_url(ref)

    def read_remote(rel: str) -> str:
        resp = sess.get(base_url + check_relative_path(rel), timeout=30)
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
