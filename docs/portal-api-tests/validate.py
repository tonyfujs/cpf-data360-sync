"""Validate the spec against the official OAS 3.2 schema and strict schema-base."""
import functools
import json
import pathlib
import sys
import urllib.request

import jsonschema
import yaml
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

SPEC = pathlib.Path(__file__).parent.parent / "data360-portal-api.yaml"


@functools.lru_cache(None)
def fetch(uri):
    req = urllib.request.Request(uri, headers={"Accept": "application/json", "User-Agent": "oas-check"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


reg = Registry(retrieve=lambda u: Resource.from_contents(fetch(u), default_specification=DRAFT202012))
doc = yaml.safe_load(open(SPEC, encoding="utf-8"))
total = 0
for name in ("schema", "schema-base"):
    v = jsonschema.Draft202012Validator(fetch(f"https://spec.openapis.org/oas/3.2/{name}/2025-09-17"), registry=reg)
    errs = list(v.iter_errors(doc))
    total += len(errs)
    print(f"{name}: {len(errs)} errors")
    for e in errs[:20]:
        print("  ", "/".join(map(str, e.absolute_path)), "->", e.message[:200])
sys.exit(1 if total else 0)
