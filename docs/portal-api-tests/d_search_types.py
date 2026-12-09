"""Discover required fields and field types for each Search POST operation."""
import json
import re

import yaml

from lib import HERE, call

SPEC = HERE.parent / "data360-portal-api.yaml"
spec = yaml.safe_load(open(SPEC, encoding="utf-8"))

EXTRA = ["site", "data_classification", "query_string", "types", "items_per_page", "skip",
         "orderby", "top", "fields", "select", "filter", "facets", "sub_type", "topic_id"]

results = {}
for path, item in spec["paths"].items():
    op = item.get("post")
    if not op or op["tags"] != ["Search"]:
        continue
    props = list(op["requestBody"]["content"]["application/json"]["schema"]["properties"])
    fields = list(dict.fromkeys(props + EXTRA))
    out = {"spec_fields": props, "empty": None, "types": {}}
    r = call(f"types{path}_empty", "POST", path, json_body={})
    out["empty"] = {"status": r["status"], "body": r["_full"]}
    for f in fields:
        verdict = None
        for probe in (True, "x"):
            r = call(f"types{path}_{f}_{type(probe).__name__}", "POST", path,
                     json_body={f: probe}, save=False)
            errs = (r["_full"] or {}).get("errors") if isinstance(r["_full"], dict) else None
            conv = None
            if errs:
                for k, v in errs.items():
                    if k.lower().lstrip("$.").startswith(f.lower()) and "could not be converted" in " ".join(v):
                        m = re.search(r"converted to ([^.]+(?:\.[^. ]+)*)\.", " ".join(v))
                        conv = m.group(1) if m else " ".join(v)
            if conv:
                verdict = conv
                break
            verdict = f"accepts {type(probe).__name__}"
        out["types"][f] = verdict
    results[path] = out
    print(f"\n=== {path}")
    print("  empty ->", out["empty"]["status"], json.dumps((out["empty"]["body"] or {}).get("errors", out["empty"]["body"]))[:400])
    for f, t in out["types"].items():
        mark = "" if f in props else "   (not in spec)"
        print(f"  {f:24} {t}{mark}")

json.dump(results, open(HERE / "search_types.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False, default=str)
