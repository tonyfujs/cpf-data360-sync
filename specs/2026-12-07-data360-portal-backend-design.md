# Data360 Portal API backend for cpf-data360-sync: design and transition

## Context

The job reads observations from `https://data360api.worldbank.org/data360/data` (the "legacy"
API), which is about to be deprecated. Its replacement is the Data360 Portal API
(`.../data360/portal/v1/data`), documented and tested in `docs/data360-portal-api.yaml` and
`docs/data360-portal-api-findings.md`.

Goal: a second, switchable backend. One ENV variable picks it. Inputs (the
`cpf-indicator-selection` files) and outputs (the four pins and their schemas) do not change.

### What the live comparison showed (2026-12-07, read-only GETs)

The figures are for the `DEV` branch of cpf-indicator-selection, read from GitHub: 4 themes,
93 indicators. The design was first drawn up against a local checkout that was 21 commits
behind (2 themes, 50 indicators); the findings below were re-checked on the real branch.

| Finding | Consequence for the design |
|---|---|
| Portal `/data` returns one unpaginated JSON array of series (`xAxis` / `yAxis`), with a UTF-8 BOM, and `database_id` / `indicator_id` parameters | A separate client is needed; the legacy one cannot be pointed at it |
| Exploding the series into rows and dropping `null` values gives exactly the legacy rows. 88 of the 93 indicators have identical tidy output on both backends | An adapter at the fetch is enough; nothing downstream needs to change |
| Monthly periods are `2001-APR` on the portal, `2001-04-01` on legacy. Annual (`2020`) and quarterly (`2006-Q1`) are the same | The portal client converts `YYYY-MMM` to `YYYY-MM-01`. Otherwise `most_recent`, which compares periods as text, picks the wrong month |
| `CPF_TIME_FROM` has no effect today: both APIs ignore `timePeriodFrom` unless `timePeriodTo` is also sent. Pins hold every year | Keep as is on both backends (decided), document as a known gap |
| The `WB_ES` database (three `DEV` indicators): portal returns every series with empty `xAxis` / `yAxis`; legacy returns the observations (periods stored as `2008.0`) | Upstream defect. Reported as `empty`, no fallback (decided). Raise with the API owners |
| `OECD_RSGLOBAL` / `FP_TAX_REV` (`tax_revenue`) holds 2,078,824 observations. The portal sends them in one 131 MB response (about 80 s). The legacy client stops after 1,000 pages, so it reads fewer than half | `series_to_rows` builds the rows by exploding a frame of the series, which peaks at about 1.7 GB of memory. The two backends differ on this indicator, and the portal is the complete one |
| A portal render of the 93 indicators takes about 5 minutes. Fetching them through legacy takes about two hours | Renders get much faster on the portal |

### Decisions taken

1. **Keep all years.** The portal backend returns what legacy returns today. `CPF_TIME_FROM`
   stays ineffective and is documented; fixing it is a separate change.

   *Superseded on 2026-12-08.* The job now sends a start and an end year to both backends
   (`CPF_TIME_FROM`, default 2000, and `CPF_TIME_TO`, default the year of the refresh), and
   drops any other year it receives. Both backends still return the same rows. The statements
   below that `CPF_TIME_FROM` has no effect describe the job before that change; see the
   README, "What changed when the year range started to apply".
2. **No per-indicator fallback.** One backend per run. An indicator the portal cannot serve is
   `empty` or `error` in the report, as today.
3. **Parity gate is a compare command**, `python -m cpf_sync.compare_backends`.
4. **Architecture: adapter at the fetch.** `CPF_DATA360_BACKEND = legacy | portal`.

## Design

```
CPF_DATA360_BACKEND = legacy (default) | portal

pipeline.fetch_all_observations
  |- legacy -> data360_client.fetch_indicator_observations      (unchanged)
  '- portal -> data360_portal_client.fetch_portal_observations  (new)
        |  same rows either way: REF_AREA, TIME_PERIOD, OBS_VALUE + dimension columns
        v
  normalize_observations -> assemble_data -> pins -> report      (unchanged)
```

### 1. Portal client: `cpf_sync/data360_portal_client.py` (new)

- `PORTAL_DATA_URL = "https://data360api.worldbank.org/data360/portal/v1/data"`
- `fetch_portal_observations(dataset_id, indicator_id, *, time_from=None, time_to=None,
  session=None, base_url=PORTAL_DATA_URL, timeout=PORTAL_TIMEOUT) -> pd.DataFrame`
  (`PORTAL_TIMEOUT = 300`: the slowest first byte seen was 165 s; it was 120 until 2026-12-09)
  Same call signature and return contract as `data360_client.fetch_indicator_observations`.
  - One `GET` with `database_id`, `indicator_id`; `timePeriodFrom` / `timePeriodTo` passed
    through only when given, exactly as the legacy client does (so a lone `time_from` is
    ignored by the API on both backends).
  - `resp.raise_for_status()`, then `json.loads(resp.content.decode("utf-8-sig"))` because
    `Response.json()` rejects the BOM.
  - A body that is not a list raises `ValueError` (for example a legacy URL given to the
    portal backend).
- `series_to_rows(series) -> pd.DataFrame`: one row per observation. Each row carries the
  series' code columns (everything except `range` and `data`) plus `TIME_PERIOD` and
  `OBS_VALUE`. `null` values are dropped (legacy has no such rows). `xAxis` and `yAxis` of
  different lengths raise `ValueError`. No series gives an empty frame. The rows are built
  with `DataFrame.explode` on the two axes, not as one dict per observation, to hold the
  largest indicator in memory.
- `legacy_period(period) -> str`: `2001-APR` -> `2001-04-01`; anything else is returned as is.

`data360_client.py` is not edited; it stays a verbatim copy of cpf-api's module.
`normalize_observations` and its helpers are shared by both backends.

### 2. Backend switch: `cpf_sync/pipeline.py`

- `DEFAULT_BACKEND = "legacy"`; `BACKEND_URLS = {"legacy": DATA_URL, "portal": PORTAL_DATA_URL}`.
- `resolve_data360_backend(raw) -> str`: parses `CPF_DATA360_BACKEND` (trimmed, case-insensitive).
  Unset or blank means the default. Any other value raises `ValueError` naming the valid ones,
  before any fetch.
- `resolve_data360_url(raw, backend=DEFAULT_BACKEND)`: unset now means `BACKEND_URLS[backend]`.
  The `http(s)://` check is unchanged.
- `_backend_fetch(backend)`: returns `fetch_portal_observations` or
  `fetch_indicator_observations`, looked up at call time. The ~15 existing tests that
  monkeypatch `pipeline.fetch_indicator_observations` keep working untouched.
- `fetch_all_observations(..., data_url: str | None = None, backend: str = DEFAULT_BACKEND)`
  and `run_theme(..., data_url=None, backend=DEFAULT_BACKEND)`: `data_url=None` means the
  backend's default URL. The fetch is called exactly as today
  (`fetch(dataset_id, indicator_id, time_from=, session=, base_url=)`).
- `main()` and `cpf-data360-sync.qmd`: resolve the backend first, then the URL; pass both to
  `run_theme`. The report's Configuration table gets a row
  `Data360 backend (CPF_DATA360_BACKEND)`; `main()` prints it.

`CPF_DATA360_URL` keeps its meaning: an override of the endpoint for the selected backend (for
example the PRE-PROD portal, `.../data360/preview/portal/v1/data`). If it names the other
backend's API, every fetch fails and the theme error says so through the existing
`fetch_errors_note` (already in the working tree).

**Update 2026-12-08:** `CPF_DATA360_URL` was removed, with `resolve_data360_url` and the
`data_url` parameters; the backend alone picks the endpoint (`BACKEND_URLS`). A content that
still set it to the legacy URL sent the portal client to the legacy API, and every fetch failed
with `417`. Reading another server, such as the PRE-PROD portal, needs a new `BACKEND_URLS` entry.

**What does not change:** pin names, pin schemas, `fetch_report` keys, `records`,
`indicator_metadata`, the themes index, the selection contract, cpf-api. The backend name
appears only in the HTML report and the log.

### 3. Compare command: `cpf_sync/compare_backends.py` (new, temporary)

`python -m cpf_sync.compare_backends` publishes nothing and exits 1 on any difference.

- Reads the selection and the FMR reference as `pipeline.main()` does. Honours
  `CPF_SELECTION_DIR`, `CPF_SELECTION_REF`, `CPF_THEMES`, `CPF_MAX_INDICATORS`. Each backend
  uses its default URL; `CPF_DATA360_URL` is ignored (one variable cannot name two endpoints).
- Per theme, calls `fetch_all_observations` twice, `backend="legacy"` and `backend="portal"`,
  so it compares the pipeline's own output with no second copy of the logic.
- `compare_runs(legacy, portal) -> list[dict]`, one row per indicator: both statuses and row
  counts, rows only in legacy, rows only in portal, rows whose value differs (exact), largest
  absolute difference, both error texts. An indicator differs when the statuses differ, the
  error texts differ, or the tidy frames differ.
- Prints one line per indicator and a summary (`N of M indicators differ`).

A full run takes as long as a legacy fetch (about two hours for the `DEV` selection). It is
deleted with the legacy backend.

### 4. Error handling

Unchanged model: per-indicator failures are isolated and reported; a sector left with no data
fails its theme; the run fails at the end. New failure modes land in the same places:

| Situation on the portal | Result |
|---|---|
| Unknown `indicator_id` (`200 []`) or series with no observations | indicator `empty` |
| Unknown `database_id` (`417`), `400`, `401` | indicator `error` (`HTTPError`) |
| `429`, `5xx` | retried by `build_session`, then `error` |
| Non-list body, axis length mismatch | indicator `error` (`ValueError`) |
| Invalid `CPF_DATA360_BACKEND` | run fails at setup, before any fetch |

## Files

| File | Change |
|---|---|
| `cpf_sync/data360_portal_client.py` | new: portal client |
| `cpf_sync/compare_backends.py` | new: compare command |
| `cpf_sync/pipeline.py` | backend switch (section 2), docstring ENV list |
| `cpf-data360-sync.qmd` | resolve and pass the backend, config table row, backend-neutral wording in "Themes" |
| `cpf_sync/__init__.py` | provenance note: the two new modules are this repo's own |
| `tests/test_data360_portal_client.py` | new |
| `tests/test_compare_backends.py` | new |
| `tests/test_pipeline.py` | add backend tests; existing tests untouched |
| `README.md` | ENV table (`CPF_DATA360_BACKEND`, `CPF_DATA360_URL`, `CPF_TIME_FROM` note), layout, new section "Data360 backends and the switch to the portal API" (compare command, rollout, rollback, known gaps, removal checklist), `-x docs` in the manifest command |
| `docs/data360-portal-api-findings.md` | three more issues for the API owners: empty series for the `WB_ES` database; `YYYY-MMM` monthly periods; the unpaginated 131 MB response |
| `specs/2026-12-07-data360-portal-backend-design.md` | new: this design, as the repo's record (same place as the existing plan in `specs/`) |
| `manifest.json` | regenerated: adds the new modules and tests, excludes `docs/` (untracked today, 190 files) |

Reused as is: `normalize_observations`, `fetch_all_observations`, `make_fetch_progress`,
`build_session`, `load_selection`, `select_themes`, `parse_theme`, `load_country_reference`,
`fetch_reference_payloads`, `fetch_errors_note`.

## Implementation steps (tests first at each step)

1. Save this design in `specs/`.
2. **Portal client.** Tests in `tests/test_data360_portal_client.py` with a fake session that
   returns BOM-prefixed bytes:
   - series become rows with code columns, `TIME_PERIOD`, `OBS_VALUE`
   - a body with a BOM and one without both parse
   - `null` values dropped; a series with empty axes gives no rows; `[]` gives an empty frame
   - `2001-APR` -> `2001-04-01`; `2020`, `2006-Q1` and an unknown suffix unchanged
   - sends `database_id` / `indicator_id`; time parameters only when given; uses `base_url`
   - HTTP error raises; non-list body and axis length mismatch raise `ValueError`
   - parity: the same observations as legacy rows and as portal series give equal
     `normalize_observations` output, including `most_recent=True` on monthly data
   Then write the module.
3. **Backend switch.** Tests in `tests/test_pipeline.py`:
   - `resolve_data360_backend`: default, `" Portal "`, invalid value raises
   - `resolve_data360_url` default per backend
   - `fetch_all_observations(backend="portal")` calls the portal fetch with `PORTAL_DATA_URL`;
     with the default it calls the legacy one
   - `run_theme(..., backend="portal")` publishes through the portal fetch
   Then edit `pipeline.py` and the `.qmd`.
4. **Compare command.** Tests in `tests/test_compare_backends.py` with both fetches faked:
   identical runs give no differences; a missing row, a changed value and a changed status are
   each reported; `main()` returns 1 on a difference and 0 otherwise. Then write the module.
5. **Docs**: README, `cpf_sync/__init__.py`, findings.
6. **Manifest**: `rsconnect write-manifest quarto . --overwrite` with the README's excludes
   plus `-x docs`; check that every listed path is tracked or about to be.

## Transition

Default stays `legacy`, so merging changes nothing until a content sets the variable.

1. **Merge to `DEV`.** The DEV content redeploys and still runs on legacy.
2. **Compare** locally, for the selection each content reads:
   `CPF_SELECTION_REF=DEV python -m cpf_sync.compare_backends`, with `CPF_SELECTION_DIR`
   unset so that the branch is read from GitHub. `main` has no `themes.yaml` yet, so only
   `DEV` can be compared today. Full run of 2026-12-07 on `DEV` (4 themes, 93 indicators):
   89 the same (88 with the same observations, `poverty_headcount_rate` with the same
   error) and 4 different:
   - `electricity_constraint_manufacturing`, `annual_employment_growth` and
     `labor_productivity_growth`: the `WB_ES` database has no data on the portal (legacy
     470, 471 and 468 country-years).
   - `tax_revenue`: legacy 1,980 country-years, portal 3,909, and 1,500 shared ones with a
     different value. The legacy client stops after 1,000 pages; the portal has it all.

   Raise each real difference with the API owners (the findings file is the list).
3. **DEV content:** set `CPF_DATA360_BACKEND=portal`, "Render now". Check the report: the
   Configuration table shows `portal`; indicator statuses match the previous render apart from
   the known gaps. Restart `dev-cpf-api`, check the DEV app.
4. **PROD:** merge `DEV` -> `main` (still legacy by default). When the compare result is
   acceptable, set `CPF_DATA360_BACKEND=portal` on the PROD content, render, restart `cpf-api`.
5. **Rollback** at any point: unset the variable (or set `legacy`), render, restart the API.
6. **Later PR:** flip `DEFAULT_BACKEND` to `portal`. `legacy` stays selectable while the old
   endpoint lives.
7. **After the old endpoint is switched off:** delete `fetch_indicator_observations` and
   `DATA_URL` from `data360_client.py`, the `CPF_DATA360_BACKEND` switch,
   `compare_backends.py` and its tests, and `docs/portal-api-tests/` (as its README says).

Open items that can hold steps 3 and 4:

- The three `WB_ES` indicators have no data on the portal. On the portal backend they are
  `empty`; Infrastructure and Prosperity still published in the trial render, because each
  sector concerned has another indicator with data. Whether a content switches before the
  API owners fix it is your call at that step.
- `tax_revenue` needs about 1.7 GB of memory on the portal backend. Check the memory the
  content has on Connect before switching it.

Found in the selection during the comparison, to fix in cpf-indicator-selection (both
backends are affected in the same way):

- `poverty_headcount_rate` filters on `URBANISATION`, which `WB_PIP` spells `URBANIZATION`,
  so the indicator fails.
- `tax_revenue` fixes only `UNIT_MEASURE`. The data also varies by revenue category and by
  sector, so the published value is an average over those series, not the total.

## Verification

1. `pytest`: all existing tests pass unchanged, plus the new ones.
2. Quick live compare:
   `CPF_SELECTION_REF=DEV CPF_THEMES=planet CPF_MAX_INDICATORS=5 python -m cpf_sync.compare_backends`
   -> one line per indicator, all `same`, exit code 0.
3. Full live compare (same command without the two limits) -> the list of real differences.
   On 2026-12-07 it listed four of 93 (Transition, step 2).
4. End-to-end render on the portal to a separate local board:
   `CPF_DATA360_BACKEND=portal CPF_PINS_BOARD=folder CPF_PINS_FOLDER=./data/pins-portal CPF_SELECTION_REF=DEV quarto render cpf-data360-sync.qmd`
   -> the report shows backend `portal` and selection ref `DEV`, with four themes; the
   observations parquet has the contract's nine columns; the metadata JSON has the
   contract's seven keys.
5. A render without the variable behaves as before (backend `legacy` in the report).
6. Optional contract check: point a local cpf-api at `./data/pins-portal` as in the README.

## Out of scope (follow-ups)

- Making `CPF_TIME_FROM` take effect (changes pin contents; do it on both backends at once).
- Using the portal's `filters` parameter to send `dimensions` to the API.
- Recording the backend in the pins (would change the metadata schema).
