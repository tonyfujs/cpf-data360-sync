"""
cpf_sync
========
Vendored refresh-pipeline modules for the CPF Data360 sync job.

These modules are extracted from ``cpf-api/src`` so the refresh can run as a
standalone, scheduled Posit Connect Quarto job (see ``cpf-data360-sync.qmd``).

Provenance / keep-in-sync note
------------------------------
  * ``data360_client`` / ``reference_client`` / ``indicator_yaml`` are **verbatim
    copies** of the cpf-api ``src`` modules of the same name (refresh-only there —
    nothing in the API imports them). Copy updates over 1:1.
  * ``reference`` is a **trimmed slice** of cpf-api ``src/data_inputs.py`` — only
    the FMR/SDMX reference parsing the refresh needs (``load_country_reference`` +
    ``_attach_classification_codes`` + helpers). The ``configure()`` globals and
    ``load_aggregation_exclusions`` stay in cpf-api (API-only).
  * ``pin_store`` is a **trimmed slice** — ``get_board`` + ``write_snapshot`` only
    (the read side / ``Snapshot`` stay in cpf-api).
  * ``pipeline`` is cpf-api ``src/refresh.py`` with its imports rewired to
    ``cpf_sync.*``.

The cross-repo contract is the **pin schema**, not this code: three pins
(``cpf_observations`` parquet, ``cpf_country_reference`` parquet, ``cpf_metadata``
json) with the shapes cpf-api's ``read_snapshot`` expects.
"""
