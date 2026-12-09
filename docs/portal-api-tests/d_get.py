"""Discover behaviour of /metadata, /data, /dimensions and /adminmetadata."""
import json

from lib import call, show

IND, DB = "WB_WDI_SP_POP_TOTL", "WB_WDI"
FILT = json.dumps([{"filterColumn": "REF_AREA", "filterValue": "IND"}])


def run(case, method, path, **kw):
    r = call(case, method, path, **kw)
    show(r, body_chars=400)
    return r


# ---- find ids for every metadata type via public search
ids = {"indicator": IND, "dataset": DB}
for t in ["dataset", "document", "analytics", "indicator"]:
    r = call(f"pub_types_{t}", "POST", "/public_data360_search",
             json_body={"types": [t], "items_per_page": 3}, save=False)
    res = (r["_full"] or {}).get("results", []) if isinstance(r["_full"], dict) else []
    print(f"public search types=[{t}] -> {r['status']} count={(r['_full'] or {}).get('count') if isinstance(r['_full'], dict) else r['_full']}",
          [(x.get('idno'), x.get('type'), x.get('subtype')) for x in res])
    if res and t not in ids:
        ids[t] = res[0]["idno"]
print("ids:", ids)

# ---- /metadata
for t, i in ids.items():
    run(f"metadata_{t}", "GET", "/metadata", params={"type": t, "id": i})
run("metadata_type_upper", "GET", "/metadata", params={"type": "INDICATOR", "id": IND})
run("metadata_bad_type", "GET", "/metadata", params={"type": "bogus", "id": "x"})
run("metadata_unknown_id", "GET", "/metadata", params={"type": "indicator", "id": "NOPE_XYZ"})
run("metadata_missing_all", "GET", "/metadata")
run("metadata_missing_id", "GET", "/metadata", params={"type": "indicator"})
run("metadata_mismatch", "GET", "/metadata", params={"type": "dataset", "id": IND})

# ---- /data
base = {"database_id": DB, "indicator_id": IND, "timePeriodFrom": "2020", "timePeriodTo": "2021"}
r0 = run("data_ok", "GET", "/data", params=base)
run("data_filters", "GET", "/data", params={**base, "filters": FILT})
run("data_latest", "GET", "/data", params={"database_id": DB, "indicator_id": IND, "isLatestData": "true"})
run("data_latest_filters", "GET", "/data", params={"database_id": DB, "indicator_id": IND, "isLatestData": "true", "filters": FILT})
run("data_skip_top", "GET", "/data", params={**base, "skip": 5, "top": 3})
run("data_bad_year", "GET", "/data", params={**base, "timePeriodFrom": "20x0"})
run("data_full_date", "GET", "/data", params={**base, "timePeriodFrom": "2020-01-01"})
run("data_bad_filters", "GET", "/data", params={**base, "filters": "not-json"})
run("data_missing_db", "GET", "/data", params={"indicator_id": IND})
run("data_missing_all", "GET", "/data")
run("data_unknown_ind", "GET", "/data", params={"database_id": DB, "indicator_id": "NOPE_XYZ"})
run("data_unknown_db", "GET", "/data", params={"database_id": "NOPE_DB", "indicator_id": IND})
print("data_ok headers:", r0["resp_headers"])

# ---- /dimensions
dbase = {"database_id": DB, "indicator_id": IND}
run("dimensions_ok", "GET", "/dimensions", params=dbase)
for f in ["csv", "CSV", "json", "xml"]:
    run(f"dimensions_format_{f}", "GET", "/dimensions", params={**dbase, "format": f})
run("dimensions_accept_csv", "GET", "/dimensions", params=dbase, headers={"Accept": "text/csv"})
run("dimensions_top_skip", "GET", "/dimensions", params={**dbase, "top": 2, "skip": 1})
run("dimensions_filters", "GET", "/dimensions", params={**dbase, "filters": FILT})
run("dimensions_latest", "GET", "/dimensions", params={**dbase, "isLatestData": "true"})
run("dimensions_time", "GET", "/dimensions", params={**dbase, "timePeriodFrom": "2020", "timePeriodTo": "2021"})
run("dimensions_missing_ind", "GET", "/dimensions", params={"database_id": DB})
run("dimensions_unknown_ind", "GET", "/dimensions", params={"database_id": DB, "indicator_id": "NOPE_XYZ"})

# ---- /adminmetadata (POST, body {type, ids})
run("admin_get", "GET", "/adminmetadata", params={"type": "indicator", "id": IND})
run("admin_post_ids_list", "POST", "/adminmetadata", json_body={"type": "indicator", "ids": [IND]})
run("admin_post_ids_str", "POST", "/adminmetadata", json_body={"type": "indicator", "ids": IND})
run("admin_post_dataset", "POST", "/adminmetadata", json_body={"type": "dataset", "ids": [DB]})
if "document" in ids:
    run("admin_post_document", "POST", "/adminmetadata", json_body={"type": "document", "ids": [ids["document"]]})
run("admin_post_multi", "POST", "/adminmetadata", json_body={"type": "indicator", "ids": [IND, "WB_WDI_NY_GDP_MKTP_CD"]})
run("admin_post_analytics", "POST", "/adminmetadata", json_body={"type": "analytics", "ids": ["x"]})
run("admin_post_bad_type", "POST", "/adminmetadata", json_body={"type": "bogus", "ids": [IND]})
run("admin_post_unknown", "POST", "/adminmetadata", json_body={"type": "indicator", "ids": ["NOPE_XYZ"]})
run("admin_post_empty", "POST", "/adminmetadata", json_body={})
run("admin_post_type_true", "POST", "/adminmetadata", json_body={"type": True, "ids": [IND]})
print("ids:", ids)
