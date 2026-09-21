# cpf-data360-sync

A standalone, **scheduled Posit Connect job** that refreshes the data pins the
[`cpf-api`](https://github.com/WB-DECIS/cpf-api) benchmarking API reads at startup.

The job is a single Quarto document — [`cpf-data360-sync.qmd`](cpf-data360-sync.qmd).
Rendering it pulls the selected indicators from the **World Bank Data360 API** and
the country classification from the **WB SDMX FMR**, then publishes three pins.
On Connect the document is scheduled to re-render on a cadence; each render
re-executes the code, so the pins stay fresh. It renders an HTML report of what
it did (per-indicator fetch status, row counts, timestamp).

The refresh runs on its own schedule, fully decoupled from the API.

## Where this fits

This job is the **second of four repositories** behind the CPF Planet diagnostics. Upstream it
reads the indicator list from
[`cpf-indicator-selection`](https://github.com/WB-DECIS/cpf-indicator-selection) (straight off
`main`) plus observations from Data360 and the country reference from the WB SDMX FMR.
Downstream, [`cpf-api`](https://github.com/WB-DECIS/cpf-api) reads the pins this job writes,
and [`cpf-report`](https://github.com/WB-DECIS/cpf-report) is the Shiny app people see.

<!-- Diagram mirrored from cpf-report/README.md — update all four repos together. -->

```mermaid
flowchart LR
    subgraph ext["External sources"]
        direction TB
        d360[("Data360 API")]
        fmr[("WB SDMX FMR")]
    end

    sel["cpf-indicator-selection<br/>indicator-selection.yaml"]
    sync["cpf-data360-sync<br/>scheduled Quarto job"]
    pins[("Connect pins board<br/>3 pins")]
    api["cpf-api<br/>FastAPI"]
    rep["cpf-report<br/>R / Shiny app"]
    user(["Browser"])

    sel -->|"raw.githubusercontent, main branch"| sync
    d360 -->|"observations"| sync
    fmr -->|"country reference"| sync
    sync -->|"writes on every render"| pins
    pins -->|"read ONCE at API startup"| api
    api -->|"HTTPS + Authorization: Key"| rep
    rep --> user

    classDef repo fill:#5DA5DA,stroke:#2d6a9f,color:#fff
    classDef store fill:#BFBD3B,stroke:#8a881f,color:#000
    classDef extsrc fill:#eeeeee,stroke:#999999,color:#000
    classDef here fill:#a32c1f,stroke:#5c180f,color:#fff,stroke-width:3px
    class sel,sync,api,rep repo
    class pins store
    class d360,fmr extsrc
    class sync here
```

> **The whole chain — contracts, environment variables, what to re-run when an indicator
> changes, and the known sharp edges — is documented once, in
> [cpf-report → System architecture](https://github.com/WB-DECIS/cpf-report#system-architecture).**
>
> The one most likely to bite you here: a green render **does not** refresh a running
> `cpf-api`. That service loads the pins once at process start, so the Connect content has to
> be restarted before new data reaches the app.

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

## Repository layout

```
cpf-data360-sync.qmd     # the scheduled job (thin orchestrator + report)
cpf_sync/                # vendored refresh pipeline
  __init__.py            # package marker + provenance notes
  data360_client.py      # Data360 HTTP client   (verbatim from cpf-api/src)
  reference_client.py    # FMR HTTP client        (verbatim from cpf-api/src)
  indicator_yaml.py      # enriched-YAML loader    (verbatim from cpf-api/src)
  reference.py           # FMR/SDMX parsing + load_country_reference (trimmed data_inputs)
  pin_store.py           # get_board + write_snapshot (trimmed)
  pipeline.py            # the refresh functions (cpf-api/src/refresh.py, imports rewired)
tests/                   # unit tests for cpf_sync/ (moved from cpf-api + reference coverage)
requirements.txt
requirements-dev.txt     # pytest, pytest-cov
```

## Local setup & dry-run

```bash
# create + activate the venv (uv recommended)
uv venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

uv pip install -r requirements.txt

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

The fetch prints one line per indicator to stderr, so progress is visible when
running interactively or headless (below). During a full `quarto render` the
Jupyter engine captures cell output, so to watch progress live point
`CPF_FETCH_PROGRESS_LOG` at a file and `tail -f` it from a second terminal:

```bash
CPF_FETCH_PROGRESS_LOG=./fetch-progress.log quarto render cpf-data360-sync.qmd
tail -f ./fetch-progress.log     # in another terminal
```

Open `cpf-data360-sync.html` to read the refresh report. You can also run the
pipeline headless (no report), which is handy for debugging — here progress
lines stream straight to the terminal:

```bash
CPF_PINS_BOARD=folder python -m cpf_sync.pipeline
```

### Contract check against cpf-api

Point a local cpf-api at the folder board this job just wrote and confirm it
loads without error:

```bash
# in the cpf-api repo, against ../cpf-data360-sync/data/pins
CPF_PINS_BOARD=folder CPF_PINS_FOLDER=../cpf-data360-sync/data/pins uvicorn main:app
# then: GET http://127.0.0.1:8000/get_data?country=JOR  → 200
```

## Tests

The `cpf_sync/` package is unit-tested (no network — HTTP sessions are faked and
the reference parsers run on synthetic Fusion-JSON payloads). The client/pipeline
tests were moved here from cpf-api when the refresh was extracted; `reference.py`
gets its own tests so this repo stays self-verifying against drift in its copy.

```bash
uv pip install -r requirements-dev.txt
pytest
```

## Deploy to Posit Connect

Publish the **source** (not a pre-rendered file) so Connect re-executes the code
on each scheduled run. Requires the [Quarto CLI](https://quarto.org) installed
locally and `rsconnect-python`.

```bash
uv pip install rsconnect-python

# Server URL + API key come from your shell (same convention as cpf-api).
# The _INT / _EXT suffixes distinguish the internal and external Connect instances.
export CONNECT_SERVER_INT="https://w0lxdrconn01.worldbank.org"
export CONNECT_API_KEY_INT="<your-internal-api-key>"

rsconnect deploy quarto \
  --server "$CONNECT_SERVER_INT" \
  --api-key "$CONNECT_API_KEY_INT" \
  .
```

`rsconnect` runs `quarto inspect` (pass `--quarto <path>` if Quarto isn't on
`PATH`), bundles `requirements.txt`, and Connect installs the deps and renders the
doc as `quarto-static` content. The repo ships a minimal `_quarto.yml` so
`quarto inspect .` treats this directory as a Quarto **project** (without it,
`inspect` errors with *". is not a Quarto project"*).

### Git-backed deployment (manifest.json)

Instead of pushing from your machine, you can let Connect pull from git: commit a
`manifest.json` and point Connect at the repo (**Content → New → Import from Git**).
Connect then re-deploys on each new commit to the tracked branch. Generate/refresh
the manifest from the repo root:

```bash
rsconnect write-manifest quarto . --overwrite \
  -x .env -x data -x .pytest_cache -x fetch-progress.log \
  -x cpf_sync/__pycache__ -x tests/__pycache__
```

Because `_quarto.yml` marks this a project, the manifest picks up the whole
directory — including the `cpf_sync/` package the document imports. `rsconnect`
sweeps the filesystem (**not** `.gitignore`), so the `-x` flags keep local-only
files out of the manifest: `.env` (secrets), the `data/` folder board, caches, the
fetch log, and compiled `__pycache__`. Use literal exclude paths (**not** `*` globs):
on Windows the `rsconnect.exe` launcher expands wildcards before the tool sees them,
which silently pulls the matched files back in. Cross-check that every path in
`manifest.json`'s `files` is tracked by git (`git ls-files`) — Connect deploys
exactly what the manifest lists.

Commit the generated `manifest.json` (and `requirements.txt`), then set the same
[content environment variables](#content-environment-variables) as the push deploy.

### Content environment variables

Set on the deployed content (Connect dashboard → **Vars**):

| Var | Value | Notes |
|---|---|---|
| `CPF_PINS_BOARD` | `connect` | switches `pin_write` to the Connect board |
| `CPF_PILLAR` | `planet` | *(optional)* pillar to refresh |
| `CPF_TIME_FROM` | `2000` | *(optional)* earliest year to fetch |

**Do not set `CONNECT_SERVER` / `CONNECT_API_KEY`.** Connect auto-injects both
into deployed content at run time, so `pins.board_connect()` authenticates as this
content's own identity. (Only set them manually if an admin has disabled that
injection.)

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

## Schedule

Scheduling is configured in the Connect dashboard, **not** in the `.qmd`. On the
content's **Schedule** panel, pick a cadence (e.g. weekly). Each scheduled render
re-executes the code and republishes the pins. Connect emails the owner and
collaborators if a render **fails** — which happens on any hard error (bad YAML,
FMR down, pin-write failure). Per-indicator fetch failures are isolated and shown
as warnings in the report; they do not fail the run.

## Environment variables (full reference)

| Var | Default | Purpose |
|---|---|---|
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
| `CONNECT_SERVER` / `CONNECT_API_KEY` | *(auto-injected on Connect)* | read by `pins.board_connect()` |
