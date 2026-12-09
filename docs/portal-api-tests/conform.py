"""Validate every captured response in responses/ against the spec.

For each capture: find the operation (path + method), the response object for
its status (exact code, then NXX range, then default), the media type from
Content-Type, and validate the decoded body against that schema.

Exit code 1 if any capture fails or has no matching response/media type.
"""
from __future__ import annotations

import json
import pathlib
import sys

import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

HERE = pathlib.Path(__file__).parent
SPEC = HERE.parent / "data360-portal-api.yaml"
spec = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
URI = "urn:data360-portal-spec"
registry = Registry().with_resource(URI, Resource.from_contents(spec, default_specification=DRAFT202012))


def esc(s: str) -> str:
    return s.replace("~", "~0").replace("/", "~1")


def deref(ptr: str):
    """Follow $ref chains for non-schema objects (responses). Returns (obj, pointer)."""
    node = spec
    for part in ptr.lstrip("/").split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    while isinstance(node, dict) and "$ref" in node and set(node) <= {"$ref", "summary", "description"}:
        ptr = node["$ref"].lstrip("#")
        node = spec
        for part in ptr.lstrip("/").split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
    return node, ptr


def check(rec):
    path, method = rec["path"], rec["method"].lower()
    item = spec["paths"].get(path)
    if not item or method not in item:
        return "skip", f"{method.upper()} {path} not in spec (negative probe)"
    responses = item[method]["responses"]
    st = str(rec["status"])
    key = st if st in responses else (st[0] + "XX" if st[0] + "XX" in responses else
                                      ("default" if "default" in responses else None))
    if key is None:
        return "fail", f"status {st} not documented"
    base = f"/paths/{esc(path)}/{method}/responses/{esc(key)}"
    resp, rptr = deref(base)
    via = "" if key == st else f" (via {key})"
    media = (rec["content_type"] or "").split(";")[0].strip().lower()
    content = resp.get("content")
    if not content:
        if rec["size"] == 0:
            return "pass", f"{st}{via} no body"
        return "fail", f"{st}{via} body present but response has no content"
    if media not in content:
        return "fail", f"{st}{via} media type {media!r} not in {list(content)}"
    if not rec["is_json"]:
        return "pass", f"{st}{via} {media} (non-JSON, not schema-checked)"
    sptr = f"{rptr}/content/{esc(media)}/schema"
    v = Draft202012Validator({"$ref": f"{URI}#{sptr}"}, registry=registry)
    errs = sorted(v.iter_errors(rec["body"]), key=lambda e: list(e.absolute_path))
    if errs:
        e = errs[0]
        return "fail", f"{st}{via} {media}: {len(errs)} error(s); first at /{'/'.join(map(str, e.absolute_path))}: {e.message[:160]}"
    return ("warn" if via else "pass"), f"{st}{via} {media}"


def check_examples():
    """Validate every media-type/parameter `example` and schema `examples` against its schema."""
    bad = 0
    n = 0

    def walk(node, ptr):
        nonlocal bad, n
        if isinstance(node, dict):
            if "example" in node and "schema" in node:
                n += 1
                v = Draft202012Validator({"$ref": f"{URI}#{ptr}/schema"}, registry=registry)
                errs = list(v.iter_errors(node["example"]))
                if errs:
                    bad += 1
                    print(f"EXAMPLE FAIL {ptr}: {errs[0].message[:200]}")
            if "examples" in node and isinstance(node["examples"], list) and ("type" in node or "$ref" in node):
                for i, ex in enumerate(node["examples"]):
                    n += 1
                    v = Draft202012Validator({"$ref": f"{URI}#{ptr}"}, registry=registry)
                    errs = list(v.iter_errors(ex))
                    if errs:
                        bad += 1
                        print(f"EXAMPLE FAIL {ptr}/examples/{i}: {errs[0].message[:200]}")
            for k, val in node.items():
                walk(val, f"{ptr}/{esc(str(k))}")
        elif isinstance(node, list):
            for i, val in enumerate(node):
                walk(val, f"{ptr}/{i}")

    walk(spec, "")
    print(f"examples checked: {n}, failing: {bad}")
    return bad


def main():
    ex_bad = check_examples()
    counts = {"pass": 0, "warn": 0, "fail": 0, "skip": 0}
    rows = []
    for f in sorted((HERE / "responses").glob("*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        verdict, msg = check(rec)
        counts[verdict] += 1
        rows.append((verdict, rec["case"], rec["server"], rec["method"], rec["path"], msg))
    for v, case, srv, m, p, msg in rows:
        if v != "pass" or "-v" in sys.argv:
            print(f"{v.upper():5} {case:45} {srv:8} {m:5} {p:28} {msg}")
    print("summary:", counts)
    sys.exit(1 if counts["fail"] or ex_bad else 0)


if __name__ == "__main__":
    main()
