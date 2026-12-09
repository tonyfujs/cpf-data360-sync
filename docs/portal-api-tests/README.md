# Data360 Portal API test scripts

These are the scripts used on 2026-12-07 to test the Data360 Portal API against
[`../data360-portal-api.yaml`](../data360-portal-api.yaml). The results are written up in
[`../data360-portal-api-findings.md`](../data360-portal-api-findings.md).

They stay here until the alternative backend built on this API is operational. They are not
part of the pytest suite: `pyproject.toml` limits pytest to `tests/`.

## Files

| File | What it does | Network |
|---|---|---|
| `lib.py` | Shared helper. `call()` sends one request, paced at least 0.5 s apart, and saves the response to `responses/<case>.json`. `SERVERS` maps short names (`prod`, `preview`, `qa`, …) to base URLs. | — |
| `conform.py` | Validates every saved response in `responses/` against the schema the spec declares for its operation, status code and media type. It also validates the spec's own examples. Exits 1 on any failure. | None (offline) |
| `validate.py` | Validates the spec against the official OAS 3.2 schemas. | Fetches the schemas from spec.openapis.org |
| `replay.py` | Re-sends every saved request and overwrites its capture. Run `conform.py` afterwards to check the spec against current live behaviour. | ~174 requests, about 2 minutes |
| `d_search_types.py` | Discovery: required fields and .NET field types of every Search operation. Writes `search_types.json`. | About 400 requests |
| `d_get.py` | Discovery: `/metadata`, `/data`, `/dimensions` and `/adminmetadata` behaviour. | About 50 requests |
| `d_search_ok.py` | Discovery: happy paths and options of every Search operation. | About 50 requests |
| `responses/` | The 174 saved request/response pairs. Lists are trimmed to 3 items. | — |
| `search_types.json` | Output of `d_search_types.py`. | — |

## Running

Run these from the repository root with the project virtual environment. They need only
`requests`, `pyyaml` and `jsonschema`, which are already in `requirements.txt`. On Windows, set
`PYTHONIOENCODING=utf-8`, because responses contain non-ASCII text.

```bash
python docs/portal-api-tests/validate.py      # is the spec valid OAS 3.2?
python docs/portal-api-tests/conform.py       # do the saved responses match the spec? (-v lists passes too)
python docs/portal-api-tests/replay.py        # refresh the saved responses from the live API
python docs/portal-api-tests/conform.py       # ...and check them again
```

The discovery scripts (`d_*.py`) print what they find and add captures to `responses/`. They
send many requests to the live API, so run them only when needed.

## Testing another backend

To check that another backend serves the same API:

1. Add its base URL to `SERVERS` in `lib.py`.
2. Send it the recorded requests. Each capture in `responses/` holds the `method`, `path`,
   `params` and `json` body; pass them to
   `call(new_case_id, method, path, server="<name>", params=..., json_body=...)`.
3. Run `conform.py`.

`replay.py` shows the loop. As written, it re-sends each capture to the server it was recorded
against.
