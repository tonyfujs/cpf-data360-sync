"""Shared probe helpers for the Data360 Portal API content check.

Every call is saved to responses/<case_id>.json so the conformance check can
replay the evidence later without hitting the API again.
"""
from __future__ import annotations

import json
import pathlib
import re
import time

import requests

HERE = pathlib.Path(__file__).parent
OUT = HERE / "responses"
OUT.mkdir(exist_ok=True)

SERVERS = {
    "prod": "https://data360api.worldbank.org/data360/portal/v1",
    "preview": "https://data360api.worldbank.org/data360/preview/portal/v1",
    "qa": "https://data360apiqa.worldbank.org/data360/portal/v1",
    "qa-int": "https://data360apiqa.worldbank.org/data360/int/data360/portal/v1",
    "preview-int": "https://data360api.worldbank.org/data360/int/data360/preview/portal/v1",
    "prod-int": "https://data360api.worldbank.org/data360/int/data360/portal/v1",
}

_session = requests.Session()
_session.headers["User-Agent"] = "oas-content-check"
_last = [0.0]
PAUSE = 0.5
SAMPLE_ITEMS = 3


def _trim(obj, depth=0):
    """Keep lists short so saved evidence stays small but shape-complete."""
    if isinstance(obj, list):
        return [_trim(x, depth + 1) for x in obj[:SAMPLE_ITEMS]]
    if isinstance(obj, dict):
        return {k: _trim(v, depth + 1) for k, v in obj.items()}
    return obj


def call(case_id, method, path, *, server="prod", params=None, json_body=None,
         headers=None, data=None, save=True, timeout=90):
    wait = PAUSE - (time.monotonic() - _last[0])
    if wait > 0:
        time.sleep(wait)
    url = SERVERS[server] + path
    r = _session.request(method, url, params=params, json=json_body, data=data,
                         headers=headers, timeout=timeout)
    _last[0] = time.monotonic()
    raw = r.content
    bom = raw[:3] == b"\xef\xbb\xbf"
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        body = json.loads(text) if text.strip() else None
        is_json = body is not None
    except ValueError:
        body, is_json = None, False
    rec = {
        "case": case_id,
        "server": server,
        "method": method,
        "path": path,
        "params": params,
        "json": json_body,
        "req_headers": headers,
        "status": r.status_code,
        "content_type": r.headers.get("content-type", ""),
        "allow": r.headers.get("allow"),
        "www_authenticate": r.headers.get("www-authenticate"),
        "resp_headers": {k: v for k, v in r.headers.items() if k.lower() != "set-cookie"},
        "bom": bom,
        "size": len(raw),
        "is_json": is_json,
        "body_full_len": len(body) if isinstance(body, (list, dict)) else None,
        "body": _trim(body) if is_json else None,
        "text": None if is_json else text[:2000],
    }
    if save:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", case_id)
        (OUT / f"{safe}.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False),
                                          encoding="utf-8")
    rec["_full"] = body
    return rec


def shape(o, d=0, maxd=2):
    if isinstance(o, dict):
        inner = ", ".join(f"{k}: {shape(v, d + 1, maxd) if d < maxd else type(v).__name__}"
                          for k, v in list(o.items())[:16])
        return "{" + inner + (" ..." if len(o) > 16 else "") + "}"
    if isinstance(o, list):
        return f"[{len(o)} x {shape(o[0], d + 1, maxd) if o else '-'}]"
    return type(o).__name__


def show(rec, maxd=2, body_chars=300):
    q = rec["params"] or rec["json"] or ""
    print(f"--- [{rec['case']}] {rec['server']} {rec['method']} {rec['path']} {q}")
    print(f"    HTTP {rec['status']} | {rec['content_type']} | {rec['size']}B | BOM={rec['bom']}"
          + (f" | Allow={rec['allow']}" if rec["allow"] else ""))
    full = rec["_full"]
    if rec["is_json"]:
        print("    shape:", shape(full, maxd=maxd)[:900])
        if rec["status"] >= 400:
            print("    body:", json.dumps(full, ensure_ascii=False)[:body_chars])
    else:
        print("    text:", (rec["text"] or "")[:body_chars].replace("\n", " "))
