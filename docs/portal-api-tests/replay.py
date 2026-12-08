"""Re-send every captured request and overwrite its capture with the fresh response."""
import json
import pathlib

from lib import OUT, call

recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(OUT.glob("*.json"))]
changed = []
for rec in recs:
    hdrs = rec.get("req_headers")
    data = None
    if rec["method"] == "POST" and rec["json"] is None and hdrs and "Content-Type" in hdrs:
        data = "x"
    new = call(rec["case"], rec["method"], rec["path"], server=rec["server"], params=rec["params"],
               json_body=rec["json"], headers=hdrs, data=data)
    if new["status"] != rec["status"]:
        changed.append((rec["case"], rec["status"], new["status"]))
print(f"replayed {len(recs)} captures")
for c in changed:
    print("status changed:", c)
