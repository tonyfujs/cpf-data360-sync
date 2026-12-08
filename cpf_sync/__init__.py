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
  * ``data360_portal_client`` is this repo's own: the client for the Data360
    Portal API, which replaces the API ``data360_client`` fetches from
    (``CPF_DATA360_BACKEND``; README → "Data360 backends"). It returns the same
    rows, so ``data360_client.normalize_observations`` serves both.
  * ``compare_backends`` is this repo's own and temporary: it compares the two
    backends per indicator and goes away with the legacy one.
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
