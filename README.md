# cpf-data360-sync

A standalone, **scheduled Posit Connect job** that refreshes the data pins the
[`cpf-api`](https://github.com/WB-DECIS/cpf-api) benchmarking API reads at startup.

The job is a single Quarto document — [`cpf-data360-sync.qmd`](cpf-data360-sync.qmd).
Rendering it reads the themes listed in `cpf-indicator-selection`'s `themes.yaml`
and, for each theme, validates its indicator list, pulls its indicators from the
**World Bank Data360 API** and publishes the theme's two pins. It then publishes
the country classification from the **WB SDMX FMR**, shared by every theme, and
last the themes index `cpf-api` reads. On Connect the document is scheduled to
re-render on a cadence; each render re-executes the code, so the pins stay fresh.
It renders an HTML report of what it did (one section per theme: each
indicator's Data360 query, fetch status and row counts, timestamp).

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

## The selection contract (keep in sync with cpf-indicator-selection)

The job reads, from a local checkout (`CPF_SELECTION_DIR`) or else straight off the
branch of `cpf-indicator-selection` named by `CPF_SELECTION_REF` (`main` by default,
`DEV` on the DEV content):

- `themes.yaml` — the ordered index `{id, name, file}`; its order is the app's tab
  order, and listing a theme publishes it;
- `themes/<id>.yaml` — one theme's `sectors`, each with a display `name` and its
  `indicators` (seven fields plus the optional `sector_mean` (default `true`),
  `dimensions` and `most_recent` (default `false`));
- `schema/themes-index.schema.json` and `schema/theme.schema.json` — the JSON Schemas
  both files are validated against, read from the same place as the lists.

On top of the schemas the job checks the rules a schema cannot express: theme ids
unique in the index; within a file, `short_name`s unique and sector names unique
ignoring case, spaces and underscores. A broken index fails the run; a broken
theme file fails only that theme. So does a listed `file` that is not a
`/`-separated path inside the repository (absolute, or with a `..` part): it is
refused, not read.

How the per-indicator options shape the observations (`normalize_observations`):

- **`dimensions`** keeps only the rows with the given code in each given dimension,
  before the automatic total filter. The job accepts any column of the data as a
  dimension; the names a theme file may use are the ones `schema/theme.schema.json`
  lists. A dimension missing from the data, or a code with no rows, fails the indicator
  with the codes present.
- **Several series in the seven common dimensions are refused.** An indicator that,
  after `dimensions` and the total filter, still holds several codes of `UNIT_MEASURE`,
  `SEX`, `AGE`, `URBANISATION` or `COMP_BREAKDOWN_1..3` for a country and period fails
  with `several series per country and period (<dimension>: <codes>)`: it is reported
  as `error` in the fetch report and left out of the pins. Fix it by setting
  `dimensions` in its theme file. Aggregate areas (WLD, regions) are dropped before
  this check.
- **Several rows that differ in any other column are averaged, with a warning.** Some
  databases have their own dimensions (`REVENUE_CATEGORY` and `SECTOR` in
  `OECD_RSGLOBAL`, for example). When a country and period still has several rows, the
  indicator is published as their mean and its fetch-report row carries a `warning`:
  how many country-periods are affected, the most rows in one, and each column the rows
  differ in with its codes. The render report lists these indicators under their
  theme. Fix it the same way, with `dimensions`; a dimension name the selection schema
  does not list yet has to be added there first. Several months or quarters of one
  year are different periods and give no warning.
- **Only the years from `CPF_TIME_FROM` to `CPF_TIME_TO` are published**, both
  included: 2000 to the year of the refresh unless a content sets them. Forecasts for
  later years are therefore left out. Both years are sent to Data360, and the job also
  drops any other year it receives.
- **`most_recent: true`** keeps each country-year's latest period (the latest month of
  a monthly series) instead of the year's mean, comparing `TIME_PERIOD` as text, which
  is right for zero-padded periods such as `2019-01-01`. The flag is also published in
  `indicator_metadata` for cpf-api, which then always uses the country's latest year.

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

**Known gap: a theme's two writes are not atomic.** If a pin write fails, the
theme is reported as failed and keeps its previous index entry, but
`cpf_observations_<id>` may already hold the new version while
`cpf_metadata_<id>` does not. The index lists stable names, so a cpf-api process
that starts before the next successful render reads the new observations with the
previous metadata. The render fails, so Connect alerts the owner: re-render until
it succeeds before restarting cpf-api. The fix is deferred because it changes the
contract with cpf-api: record each pin's version in the index, and have cpf-api
read `pin_read(name, version=...)`. Run-specific pin names would pile up Connect
content items that each need their access set, and pins cannot put a Connect pin
back to its previous version (Connect refuses to delete the latest one).

Inside `cpf_metadata_<id>`:

- `records` rows — served verbatim by cpf-api's `GET /indicators` — carry
  `short_name, indicator_id, full_name, sector, direction, sub_category, label`,
  **in list order** (sectors, then indicators, as in the theme file). The app takes
  its display order from them. `indicator_id` is the Data360 indicator code (e.g.
  `WB_WDI_AG_YLD_CREL_KG`); the report links each indicator name to
  `data360.worldbank.org/en/int/indicator/<id>`.
- `indicator_metadata` values carry `direction, sector, full_name, sub_category,
  label, sector_mean, most_recent` — the fields the analysis layer computes with.
  `sector_mean: false` keeps an indicator out of its sector's average;
  `most_recent: true` makes cpf-api always use the country's latest year, with no
  80-country rule and no `>2010` average. `indicator_metadata` deliberately does
  **not** carry `indicator_id`, which is presentation-only and belongs on `records`.
- `fetch_report` rows — one per indicator fetched, in list order — carry
  `short_name, dataset_id, indicator_id, dimensions, status, n_rows, n_countries`,
  plus `error` when `status` is `error`, and `warning` when the indicator was published
  as the mean of several rows per country and period. `dataset_id` / `indicator_id` are the
  Data360 database and indicator requested; `dimensions` is the theme file's
  series filter on the downloaded rows, as text (`UNIT_MEASURE=PT_GDP; SEX=_T`, `""`
  when none is set). They record the query for review, not for computing with; the
  report's per-theme tables show the same rows.

## Repository layout

```
cpf-data360-sync.qmd     # the scheduled job (thin orchestrator + report)
cpf_sync/                # vendored refresh pipeline
  __init__.py            # package marker + provenance notes
  data360_client.py      # Data360 HTTP client, legacy API + normalisation (verbatim from cpf-api/src)
  data360_portal_client.py  # Data360 HTTP client, Portal API (CPF_DATA360_BACKEND=portal)
  compare_backends.py    # python -m cpf_sync.compare_backends: legacy vs portal, per indicator
  reference_client.py    # FMR HTTP client        (verbatim from cpf-api/src)
  selection.py           # loads themes.yaml, theme files + schemas (local checkout or raw URL)
  indicator_yaml.py      # parse_theme: one theme file -> IndicatorSelection
  reference.py           # FMR/SDMX parsing + load_country_reference (trimmed data_inputs)
  pin_store.py           # get_board, pin names, per-theme / reference / index writes
  pipeline.py            # per-theme refresh, themes index, main()
tests/                   # unit tests for cpf_sync/ (no network)
  fixtures/selection/    # a copy of the cpf-indicator-selection layout (2 themes + schemas)
docs/                    # Data360 Portal API: OpenAPI description, test findings, test scripts
specs/                   # design documents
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
# in the cpf-api repo, against ../cpf-data360-sync/data/pins (bare names on a folder board)
CPF_PINS_BOARD=folder CPF_PINS_FOLDER=../cpf-data360-sync/data/pins \
  CPF_PIN_THEMES=cpf_themes uvicorn main:app
# then: GET http://127.0.0.1:8000/themes                             → one entry per theme
#       GET http://127.0.0.1:8000/get_data?country=JOR&theme=planet  → 200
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

## Data360 backends

The observations come from one of two Data360 APIs. `CPF_DATA360_BACKEND` picks it:

| Backend | Data endpoint | Client |
|---|---|---|
| `legacy` (default) | `https://data360api.worldbank.org/data360/data` | `cpf_sync/data360_client.py` |
| `portal` | `https://data360api.worldbank.org/data360/portal/v1/data` | `cpf_sync/data360_portal_client.py` |

The legacy API is about to be deprecated, and the Portal API replaces it. The backend
changes only where the observations are fetched from. The selection files, the pins and
their schemas are the same on both, so `cpf-api` cannot tell which backend a pin came
from. The report's Configuration table shows the backend of each render.

The Portal API returns one series per economy and dimension combination, with its periods
and values in two arrays. The portal client turns each series into the observation rows
the legacy API returns, and everything after the fetch (`normalize_observations` first) is
shared by both backends. The portal client also:

- strips the UTF-8 byte order mark the response starts with;
- leaves out the periods for which a series has no value;
- rewrites monthly periods from `2001-APR` to `2001-04-01`, the legacy form. Month names
  do not sort as text, and `most_recent` finds the latest month by comparing periods as
  text.

The API is described in [`docs/data360-portal-api.yaml`](docs/data360-portal-api.yaml),
with test notes in [`docs/data360-portal-api-findings.md`](docs/data360-portal-api-findings.md).
The design of this backend is in
[`specs/2026-12-07-data360-portal-backend-design.md`](specs/2026-12-07-data360-portal-backend-design.md).

### Check that both backends agree

```bash
python -m cpf_sync.compare_backends
```

This fetches every indicator of the selection through both backends, with the job's own
fetch code, and compares the observations per indicator. It prints one line per indicator,
`same` or `DIFFERENT` with what differs, and exits with 1 if any indicator differs. It
publishes nothing.

It reads `CPF_SELECTION_DIR`, `CPF_SELECTION_REF`, `CPF_THEMES`, `CPF_MAX_INDICATORS`,
`CPF_TIME_FROM` and `CPF_TIME_TO` as the job does; it does not read `.env`. Each backend
is read at its default endpoint, for the same years.
A full run is as slow as a legacy fetch: about two hours for the `DEV` selection, nearly
all of it on the legacy backend. Run it before switching a content, and again when the
selection changes.

Compare the selection the content reads. For the DEV content that is
`CPF_SELECTION_REF=DEV` with `CPF_SELECTION_DIR` unset, which reads the branch from
GitHub. A local checkout named by `CPF_SELECTION_DIR` is read as it is on disk, so pull
it first: a checkout that is behind compares an old selection.

Result on 2026-12-07 for the `DEV` selection (4 themes, 93 indicators): 89 the same and
4 different. The job still published every year then, so these counts are for all
years.

| Indicator | Theme | Legacy | Portal | Cause (see Known gaps) |
|---|---|---|---|---|
| `electricity_constraint_manufacturing` | Infrastructure | 470 country-years | none | `WB_ES` has no data on the portal |
| `annual_employment_growth` | Prosperity | 471 country-years | none | `WB_ES` has no data on the portal |
| `labor_productivity_growth` | Prosperity | 468 country-years | none | `WB_ES` has no data on the portal |
| `tax_revenue` | Prosperity | 1,980 country-years | 3,909 country-years | the legacy client reads only part of the data |

Of the 89, 88 have the same observations. `poverty_headcount_rate` fails with the same
error on both backends: its theme file filtered on `URBANISATION`, which `WB_PIP` spells
`URBANIZATION`. The theme file on `DEV` has been corrected since.

### Switch a content to the portal

The default is `legacy`, so deploying this code changes nothing until a content sets the
variable.

1. Run the comparison for the selection branch the content reads (`CPF_SELECTION_REF=DEV`
   for the DEV content). Raise each difference with the Data360 API owners, or accept it.
2. On the DEV content, set `CPF_DATA360_BACKEND=portal` and "Render now". In the report,
   check that the Configuration table shows `portal`, and that the indicator statuses
   match the previous render apart from the differences found in step 1. Restart
   `dev-cpf-api` and check the DEV app.
3. Do the same on the PROD content once DEV checks out, then restart `cpf-api`.

To go back at any point: unset the variable (or set it to `legacy`), render, and restart
the API.

### Known gaps

- **The `WB_ES` database has no data on the portal.** The Portal API returns the series
  of its indicators without any observation, while the legacy API returns them. On the
  portal backend these indicators are reported as `empty` and are left out of the pins.
  The `DEV` selection has three: `WB_ES_M_IN12` (Infrastructure,
  `electricity_constraint_manufacturing`), `WB_ES_T_PERF2` and `WB_ES_T_PERF3`
  (Prosperity, `annual_employment_growth` and `labor_productivity_growth`). It is issue 9
  in the findings file, to raise with the API owners.
- **`tax_revenue` differs, and the portal is the complete one.** `OECD_RSGLOBAL` /
  `FP_TAX_REV` holds 2,078,824 observations, 1,675,425 of them from 2000 to 2026. The
  legacy client stops after 1,000 pages of 1,000 observations, without a warning, so it
  reads only part of them. The portal backend reads them all. On all years it published
  more country-years (3,909 against 1,980) and different values for 1,500 of the shared
  ones.
- **`tax_revenue` is one very large, slow response on the portal.** The Portal API does
  not page: this indicator arrives as a single response, 131 MB for all years and 104 MB
  for 2000 to 2026, and the job needs about 1.7 GB of memory while it reads the larger
  one. The portal took between 58 and 165 seconds to start answering on 2026-12-07 and
  08. The client waits up to 300 seconds for it (`PORTAL_TIMEOUT`), more than the slowest
  seen, and tries five times, up to 25 minutes in all; the indicator is then reported as
  `error`. Check the memory the content has on Connect before switching it. Sending the theme file's `dimensions` to the portal as `filters`
  would shrink the response to a few megabytes; the job does not do that yet. It is
  issue 11 in the findings file.
- **`tax_revenue` is published as an average.** Its theme file selects only
  `UNIT_MEASURE`, and the data also varies by `REVENUE_CATEGORY` and `SECTOR`, so the
  job averages up to 286 rows per country and year and reports a `warning`. Adding
  `REVENUE_CATEGORY: _T` and `SECTOR: S13` leaves one row per country and year; both
  names first have to be allowed in cpf-indicator-selection's `schema/theme.schema.json`.

### What changed when the year range started to apply

Until 2026-12-08 the job sent only a start year, which both APIs ignore, so the pins
held every year. The first render with the year range removes, for the `DEV` selection:

- the years before 2000: 155,810 of the 402,572 published country-years (39%), in 50
  indicators;
- the years after the refresh year: 4,846 country-years of forecasts in 14 indicators
  (`WB_MPO` to 2028, `IMF_WEO` to 2031, `IMF_FFS` to 2030). Values for the refresh year
  itself stay.

Set `CPF_TIME_FROM` or `CPF_TIME_TO` on a content to publish other years. Both must be
plain years: the APIs compare a full date as text, which drops periods (an end of
`2023-12-31` loses every quarter of 2023).

### Retire the legacy backend

1. Once both contents run on `portal`, change `DEFAULT_BACKEND` to `portal` in
   `cpf_sync/pipeline.py`. The variable can then be unset on the contents; `legacy` stays
   available for as long as its endpoint answers.
2. After the legacy endpoint is switched off, delete:
   - `fetch_indicator_observations`, `DATA_URL` and `_MAX_PAGES` from
     `cpf_sync/data360_client.py` (it is then no longer a verbatim copy of cpf-api's
     module; update the note in `cpf_sync/__init__.py`);
   - `CPF_DATA360_BACKEND`, `BACKEND_URLS` and `_backend_fetch` from `cpf_sync/pipeline.py`;
   - `cpf_sync/compare_backends.py` and `tests/test_compare_backends.py`;
   - `docs/portal-api-tests/`, as its README says;
   - the comparison and switch steps of this section.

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
  -x .env -x data -x docs -x .pytest_cache -x fetch-progress.log \
  -x cpf_sync/__pycache__ -x tests/__pycache__ -x cpf-data360-sync.html -x .quarto
```

Because `_quarto.yml` marks this a project, the manifest picks up the whole
directory — including the `cpf_sync/` package the document imports. `rsconnect`
sweeps the filesystem (**not** `.gitignore`), so the `-x` flags keep local-only
files out of the manifest: `.env` (secrets), the `data/` folder board, `docs/` (API
notes and test scripts the job does not need), caches, the fetch log, compiled
`__pycache__`, and the output of a local render. Use literal exclude paths (**not** `*` globs):
on Windows the `rsconnect.exe` launcher expands wildcards before the tool sees them,
which silently pulls the matched files back in. Cross-check that every path in
`manifest.json`'s `files` is tracked by git (`git ls-files`) — Connect deploys
exactly what the manifest lists.

Then take the checksums from the committed bytes. `rsconnect` hashes the files on
disk, and with `core.autocrlf=true` (the Git for Windows default) these have CRLF
line ends, while Connect pulls the LF bytes git stores. Stage every changed file
first (`git add`): the checksums are read from the index, and a listed file git does
not hold fails the step.

```bash
python - <<'EOF'
import hashlib, json, subprocess
with open("manifest.json", encoding="utf-8") as f:
    manifest = json.load(f)
for path, entry in manifest["files"].items():
    blob = subprocess.run(["git", "show", f":{path}"], capture_output=True, check=True).stdout
    entry["checksum"] = hashlib.md5(blob).hexdigest()
with open("manifest.json", "w", encoding="utf-8", newline="\n") as f:
    f.write(json.dumps(manifest, indent=2) + "\n")
EOF
```

Commit the generated `manifest.json` (and `requirements.txt`), then set the same
[content environment variables](#content-environment-variables) as the push deploy.

### Content environment variables

Set on the deployed content (Connect dashboard → **Vars**):

| Var | Value | Notes |
|---|---|---|
| `CPF_PINS_BOARD` | `connect` | switches `pin_write` to the Connect board |
| `CPF_TIME_FROM` | `2000` | *(optional)* first year to publish |
| `CPF_TIME_TO` | *(unset)* | *(optional)* last year to publish; unset means the year of each refresh |
| `CPF_DATA360_BACKEND` | `portal` | *(optional)* fetch from the Data360 Portal API; unset means `legacy`. Set it per content when switching, see [Data360 backends](#data360-backends) |

**Unset `CPF_PILLAR`, `CPF_PIN_OBSERVATIONS`, `CPF_PIN_METADATA` and `CPF_DATA360_URL`**
if an older deployment set them. The job no longer reads them: `CPF_PIN_OBSERVATIONS`
and `CPF_PIN_METADATA` cannot name per-theme pins, and the Data360 endpoint now
follows `CPF_DATA360_BACKEND`. Leave `CPF_THEMES` and `CPF_MAX_INDICATORS` unset on
the scheduled content: the scheduled run refreshes every listed theme.

The DEV content also sets `CPF_SELECTION_REF=DEV` and `CPF_PIN_PREFIX=dev_`; see
[DEV and PROD](#dev-and-prod).

Set a `CPF_FMR_*` variable only to use another FMR artefact or version than the
built-in one; see [FMR artefact versions](#fmr-artefact-versions).

**Do not set `CONNECT_SERVER` / `CONNECT_API_KEY`.** Connect auto-injects both
into deployed content at run time, so `pins.board_connect()` authenticates as this
content's own identity. (Only set them manually if an admin has disabled that
injection.)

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

## Schedule

Scheduling is configured in the Connect dashboard, **not** in the `.qmd`. On the
content's **Schedule** panel, pick a cadence (e.g. weekly). Each scheduled render
re-executes the code and republishes the pins. Connect emails the owner and
collaborators if a render **fails** — which happens on any hard error (bad
`themes.yaml`, FMR down, a region with no name in the FMR, reference or index
write failure) and when any theme was not published. A theme is not published if its file fails validation, one of
its sectors ends up with no indicator data, or one of its pin writes fails; the
healthy themes are still published, the failed one keeps its previous pins and
index entry (after a failed write, see the known gap under
[The pin contract](#the-pin-contract-keep-in-sync-with-cpf-api)), and the last
cell of the report raises. Per-indicator fetch failures that leave their sector
with some data are shown as warnings in the report; they do not fail the run.

## FMR artefact versions

The country reference comes from five FMR artefacts. Each has a default in
`FMR_STRUCTURES` (`cpf_sync/reference_client.py`) and a variable that replaces it:

| Var | Default | Provides |
|---|---|---|
| `CPF_FMR_ECONOMIES` | `codelist/WB/CL_REF_ECONOMY/1.0.0` | country names |
| `CPF_FMR_REGIONS` | `codelist/WB/CL_AREA/2.0.0` | region names |
| `CPF_FMR_INCOME_GROUPS` | `codelist/WB/CL_REF_INCOME_LEVEL/1.0.0` | income group names |
| `CPF_FMR_REGION_CLASSIFICATION` | `hierarchy/WB/H_WB_REGIONS/2.1` | the region of each country |
| `CPF_FMR_INCOME_CLASSIFICATION` | `hierarchy/WB/H_WB_INCOME/2.0` | the income group of each country |

The value is the path in the FMR URL, `type/agency/id/version`. To change one
without a new deploy, on the DEV content first, then on PROD:

1. In the Connect dashboard → **Vars**, set the variable, for example
   `CPF_FMR_ECONOMIES` = `codelist/WB/CL_REF_ECONOMY/1.1.0`.
2. "Render now", or wait for the next scheduled render.
3. In the report, check the FMR rows of the configuration table and the number of
   classified countries (218 with the defaults).

To go back to the default, delete the variable and render again.

A value that is not a full path, has the wrong type (`codelist` or `hierarchy`), or
does not name one exact version (`~`, `latest`, `all`) fails the run before any
fetch. But **a version that exists and holds the wrong list is published without an
error**, so check what a version holds before you use it:

- **Do not just add `.0`.** The FMR renumbered these codelists from two-part to
  three-part versions, but not these hierarchies (checked 2026-12-23).
  `H_WB_REGIONS/2.1.0` does not exist, and `H_WB_INCOME/2.0.0` is not `2.0`: it is a
  historical list with 165 countries and China as low income.
- **Change `CPF_FMR_REGION_CLASSIFICATION` and `CPF_FMR_REGIONS` together.** The codes
  of the hierarchy point to one version of `CL_AREA` (`2.0.0` for `H_WB_REGIONS/2.1`).
  A region without a name there fails the run.

If the FMR answers with an error (404 after a renumbering), the run fails before any
pin is written, and the message names the path and the variable to set.

## Environment variables (full reference)

| Var | Default | Purpose |
|---|---|---|
| `CPF_SELECTION_DIR` | *(unset → GitHub)* | local `cpf-indicator-selection` checkout; else `themes.yaml`, the theme files and `schema/` are fetched from the branch `CPF_SELECTION_REF` names |
| `CPF_SELECTION_REF` | `main` | branch of `cpf-indicator-selection` to read (`DEV` on the DEV content); ignored when `CPF_SELECTION_DIR` is set |
| `CPF_FMR_ECONOMIES`, `CPF_FMR_REGIONS`, `CPF_FMR_INCOME_GROUPS`, `CPF_FMR_REGION_CLASSIFICATION`, `CPF_FMR_INCOME_CLASSIFICATION` | *(unset → the built-in artefacts)* | the FMR path of each country-reference artefact, as `type/agency/id/version`; a malformed value fails the run before any fetch. See [FMR artefact versions](#fmr-artefact-versions) |
| `CPF_THEMES` | *(unset → all)* | comma-separated theme ids to refresh; skipped themes keep their previous index entries |
| `CPF_TIME_FROM` | `2000` | first year to publish, as a four-digit year; anything else fails the run before any fetch |
| `CPF_TIME_TO` | *(unset → the year of the refresh)* | last year to publish, as a four-digit year. Unset, each render ends at its own year, so forecasts for later years are left out. A year before `CPF_TIME_FROM` fails the run |
| `CPF_DATA360_BACKEND` | `legacy` | the Data360 API to fetch from: `legacy` or `portal` (case ignored), each at its own endpoint; any other value fails the run before any fetch. See [Data360 backends](#data360-backends) |
| `CPF_MAX_INDICATORS` | *(unset → all)* | cap each theme to its first N indicators for local testing; a set value publishes a **partial** pin set (report shows a warning) |
| `CPF_FETCH_PROGRESS_LOG` | *(unset)* | optional file path; also append per-indicator fetch progress here so a `tail -f` can watch a full render live (local testing) |
| `CPF_ALLOW_PARTIAL_PUBLISH` | *(unset)* | set to `1` to allow a limited run (`CPF_THEMES` or `CPF_MAX_INDICATORS`) to publish to the `connect` board |
| `CPF_PINS_BOARD` | `folder` | `folder` (local) or `connect` |
| `CPF_PINS_FOLDER` | `data/pins` | local board directory (folder mode) |
| `CPF_PIN_PREFIX` | *(unset → none)* | prepended to every derived and default pin name before owner qualification (`dev_` on the DEV content); must match `^[a-z0-9_]*$` |
| `CPF_PIN_REFERENCE` | `<prefix>cpf_country_reference` | reference pin name (qualified with the job's account on Connect); an explicit value is used as given, without the prefix |
| `CPF_PIN_THEMES` | `<prefix>cpf_themes` | themes index pin name (qualified with the job's account on Connect); an explicit value is used as given, without the prefix |
| `CONNECT_SERVER` / `CONNECT_API_KEY` | *(auto-injected on Connect)* | read by `pins.board_connect()` |
