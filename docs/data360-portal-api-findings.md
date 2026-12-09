# Data360 Portal API: live test findings

**Tested:** 2026-12-07, against `prod-external` (`https://data360api.worldbank.org/data360/portal/v1`)
and `preprod-external` (`.../data360/preview/portal/v1`).
**Spec:** [`data360-portal-api.yaml`](data360-portal-api.yaml), now version 1.1.0.

## Summary

The first spec was written from the Word document "DATA360 API DOCUMENTATION - PORTAL API
ENDPOINTS". That document gives no HTTP methods (except for Search), no response bodies, no
authentication and no field types. Testing showed that several of the spec's guesses were wrong.
The spec now describes what the live API does.

- All 15 operations were called with valid, missing, mis-typed and invalid inputs. That took
  roughly a thousand requests, sent one at a time.
- **PRE-PROD behaves the same as PROD.** 18 representative requests gave the same status
  codes and response shapes on both.
- Every captured response validates against the updated spec:
  - 172 saved request/response pairs, re-sent at the end of testing to make sure they were current
  - live samples of every dataset and document in the catalog
  - full `/data` and `/dimensions` responses from four databases

  The QA gateway briefly answered `429` "Service is temporarily overloaded"; the spec's
  `default` response covers that.
- **QA and internal servers were not tested beyond authentication** (no credentials).

## Corrections made to the spec

| Endpoint | Before (Word document or first spec) | Observed on the live API | Spec change |
|---|---|---|---|
| All | No authentication | QA servers: `401` "missing subscription key". Internal servers: `401` "unable to verify oauth". External PROD/PRE-PROD: anonymous | Added `subscriptionKey` (`Ocp-Apim-Subscription-Key` header), `subscriptionKeyQuery` (`subscription-key` query) and `internalOAuth` (bearer) schemes; anonymous access stays allowed |
| All | One generic error object | Three error formats: ASP.NET `ProblemDetails` (`application/problem+json`), application `{code, message}` and gateway `{statusCode, message}` | Added `ProblemDetails`, `ApiError` and `GatewayError`, plus per-operation `400`/`401`/`404`/`415`/`417`/`500` responses |
| All | Generic JSON object responses | Each operation has its own shape | Named response schemas, top levels modelled, one real example each |
| `/adminmetadata` | `GET ?type&id` | `GET` → `405` (`Allow: POST`). `POST` with JSON body `{type, ids: [...]}` works | Now `POST` with a request body |
| `/data` | JSON object of observations | JSON **array**, one series per economy/dimension combination: codes, `range`, and `data.xAxis`/`data.yAxis` (values as strings). Body starts with a UTF-8 BOM | `DataSeries` schema; BOM documented |
| `/data` | `timePeriodFrom`/`timePeriodTo` filter independently | The window applies only when **both** are given; either one alone is ignored | Parameter descriptions |
| `/data` | — | Unknown `indicator_id` → `200 []`. Unknown `database_id` → `417` `EA500001` | Documented |
| `/dimensions` | `format=csv` returns `text/csv`; `top`/`skip` page the result | Always JSON. `format`, `top` and `skip` have no effect | Dropped the `text/csv` response; parameters marked as ignored |
| `/dimensions` | — | `dimensions` = every code; `dimensions_filtered` = codes left after `filters` | Documented |
| `/hierarchy` | `site` optional ("future state") | `site` is **required** when `type=topic` (`400` otherwise). `id` is not required, and is ignored for `country` | Parameter rules updated |
| Search (all) | `data_classification` is a string | It is a **list of strings**. Values are lowercase (`public`) | `DataClassification` is now an array |
| Search (all) | Site example `DATA360` | Site codes are **lowercase and case-sensitive** (`data360`, `gafs`, `dtd`, `wdi`). `DATA360` silently matches nothing | `Site` examples and description |
| `/search` | `sub_type` is a string | List of strings | Fixed |
| `/public_data360_search` | `generic_filter` is an object; `exclude` is a list of strings | `generic_filter` is an OData filter **string** (`type eq 'dataset'`). `exclude` is a list of `{field: value}` objects | Fixed |
| `/metadata` | — | Envelope `{code, message, data}`. Indicators return an IHSN `timeseries` document, datasets an IHSN `timeseries-db` document. `type` is case-sensitive | `MetadataResponse`; enum note |
| All POSTs | — | A non-JSON body returns `415` | Documented |

Required fields in every Search request body matched the Word document. They were confirmed
from the API's own validation messages.

## Issues worth raising with the API owners

These look like defects or traps for API consumers. The spec documents them as they are.

1. **UTF-8 BOM on `/data`.** Every `/data` response starts with `EF BB BF`. Strict parsers
   reject it; Python's `requests` `Response.json()` raises "Unexpected UTF-8 BOM".
   No other endpoint does this.
2. **Search backend errors surface as `500`.** An invalid `orderby`, `generic_filter` or
   `fields` value, or a negative `items_per_page`, returns
   `500 "Search API error: ... 400 (Bad Request)"`. These are client errors and should be `400`.
3. **Filtering by `types: ["document"]` or `["analytics"]` returns `500`** on both `/search`
   and `/public_data360_search`. Filtering by `sub_type` works.
4. **Unknown `database_id` on `/data` returns `417 Expectation Failed`** (`EA500001`, "Refer to
   logs for details"). A `404` or `400` would be expected.
5. **Inputs are silently ignored or accepted when they should be rejected:**
   - a malformed `timePeriodFrom`
   - `timePeriodFrom` or `timePeriodTo` given on its own
   - `format`/`top`/`skip` on `/dimensions`
   - `id` on `/hierarchy?type=country`
   - unknown body fields on every Search operation
   - an unknown `type` on `/adminmetadata`, which returns a `404` rather than a `400`
6. **Wrong case is not reported.** `site: "DATA360"` or `data_classification: ["PUBLIC"]`
   return `200` with 0 results.
7. **Misleading error message.** `/metadata?type=INDICATOR` (uppercase) returns
   "subtype_id is required when type is 'indicator'". Lowercase `indicator` works without
   any `subtype_id`.
8. **Three inconsistent error formats.** `ApiError.code` is a string (`"400"`), while
   `GatewayError.statusCode` and `ProblemDetails.status` are integers.

The next four were found on 2026-12-07 and 08 by comparing `/data` with the older
`https://data360api.worldbank.org/data360/data` endpoint, for the indicators that
cpf-data360-sync reads (the `DEV` branch of cpf-indicator-selection). The comparison can
be re-run with `python -m cpf_sync.compare_backends` (see the README, "Data360 backends").

9. **`/data` returns series with no observations for the `WB_ES` database.** Every series
   comes back with `"xAxis": []` and `"yAxis": []`, and `range: "2006 - 2026"`. The older
   endpoint returns the observations. The three `WB_ES` indicators tried:

   | Indicator | Series on `/data`, all empty | Observations on the older endpoint | Observations with `isLatestData=true` |
   |---|---|---|---|
   | `WB_ES_M_IN12` | 717 | 1,321 | 717 |
   | `WB_ES_T_PERF2` | 1,975 | 4,928 | 1,975 |
   | `WB_ES_T_PERF3` | 1,916 | 4,691 | 1,916 |

   With `isLatestData=true`, `/data` does return data: one observation per series, its
   latest, with the same period and value as the older endpoint (for example
   `"xAxis": ["2025.0"], "yAxis": ["49.012085"]`). So the portal holds the data, and it is
   the full-range response that loses it. The likely cause is the period: it is stored as
   `2025.0`, not `2025`, while `range` is given in whole years. This is not confirmed.

   No request returned the earlier observations. `isLatestData=false` changes nothing. A
   time window, a dimension filter and a `TIME_PERIOD` filter (`2008.0`) each narrow the
   list of series, which still have empty axes. With `isLatestData=true`, a time window
   keeps only the series whose latest
   period falls inside it, so the history cannot be rebuilt one year at a time.
10. **Monthly periods are month names.** `xAxis` holds `2001-APR` where the older endpoint
    returns `2001-04-01`. As text, month names do not sort in time order. Annual (`2020`)
    and quarterly (`2006-Q1`) periods are the same on both endpoints.
11. **`/data` is not paginated, and one response can be very large and slow.**
    `OECD_RSGLOBAL` / `FP_TAX_REV` returns 76,577 series (2,078,824 observations) in a
    single 131 MB response. The older endpoint pages the same data, 1,000 observations
    at a time. The time before the first byte varied widely for the same request on
    2026-12-07 and 08: about 58, 80 and 165 seconds, and over 120 seconds on several
    attempts while other requests were running. The `filters` parameter is the way to
    keep it small:

    | Request for `FP_TAX_REV` | Response | Time |
    |---|---|---|
    | no filter | 131 MB | 58 to 165 s |
    | `timePeriodFrom=2000&timePeriodTo=2026` | 104 MB | 69 s |
    | `filters`: `UNIT_MEASURE=PT_GDP` | 31.8 MB | 9 s |
    | `filters`: `UNIT_MEASURE=PT_GDP`, `REVENUE_CATEGORY=_T` | 0.9 MB | 4 s |
12. **A full date in `timePeriodFrom` or `timePeriodTo` is compared as text, and drops
    periods without an error.** Both `/data` and the older endpoint do this:
    - `timePeriodTo=2023-12-31` on quarterly data (`UNCTAD_LSC` / `UNCTAD_LSC_INDEX`)
      returns nothing after `2022-Q4`: the four quarters of 2023 are lost. `2023` as
      the end returns them.
    - `timePeriodFrom=2015-01-01` on annual data (`WB_WDI` / `WB_WDI_AG_YLD_CREL_KG`)
      starts at 2016: the year 2015 is lost.
    - `timePeriodTo=2020-06` on monthly data (`FAO_CP` / `FAO_CP_23014`) ends at May
      2020, and `2020-06-30` at June 2020.

    With two plain years the window is right on annual, monthly and quarterly data:
    inclusive at both ends, every month and quarter of the end year included, and the
    same observations from both endpoints. cpf-data360-sync therefore sends years only.

## Not verified

- **QA and internal servers:** only the authentication responses were observed. The QA gateway
  accepts the key in either the header or the query parameter: a dummy key changes the reply
  from "missing" to "invalid". The internal OAuth issuer, flow and scopes cannot be seen
  from outside.
- **No `200` was obtained for:**
  - `/metadata` for `document` and `analytics`
  - `/hierarchy` for `site`, `report` and `topic`: every id tried returned
    `404 "Hierarchy file not found."`
  - `/adminmetadata` for `document`

  These are kept as documented in the Word document, with a note.
- **`/economy_factsheets`** returned `count: 0` for every site and economy tried, so the shape
  of a factsheet item is unknown.
- **Deeply nested objects** (the IHSN metadata documents, `admin_metadata.visualization`,
  search `sources` and `connected_entities`) are left open, as agreed. Only top-level fields
  are modelled.

## How the check was run

A small Python script sent requests one at a time, at least 0.5 s apart, to the two external
servers, and saved each response. Every saved response was then validated with `jsonschema`
against the schema that the spec declares for its operation, status code and media type. The
spec's own examples were validated the same way. The spec also passes the official
OAS 3.2 schema checks.

The scripts and the saved responses are in [`portal-api-tests/`](portal-api-tests/). To
re-check after an API release, run `replay.py` and then `conform.py`; see that folder's README.
