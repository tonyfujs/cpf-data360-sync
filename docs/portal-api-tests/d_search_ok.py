"""Happy paths and option checks for every Search operation."""
import json

from lib import call, show

S = {"site": "data360", "data_classification": ["public"]}
IND = "WB_WDI_SP_POP_TOTL"


def run(case, path, body, maxd=3, chars=500):
    r = call(case, "POST", path, json_body=body)
    show(r, maxd=maxd, body_chars=chars)
    return r


def cnt(r):
    j = r["_full"]
    return j.get("count") if isinstance(j, dict) else (len(j) if isinstance(j, list) else None)


# ---- /search
a = run("search_ok", "/search", {**S, "query_string": "population", "items_per_page": 2})
b = run("search_skip", "/search", {**S, "query_string": "population", "items_per_page": 2, "skip": 2}, maxd=1)
print("  skip changes first result:", a["_full"]["results"][0]["idno"], "->", b["_full"]["results"][0]["idno"])
for extra in [{"types": ["indicator"]}, {"types": ["dataset"]}, {"economy_codes": ["IND"]},
              {"database_names": ["WB_WDI"]}, {"orderby": "name asc"}, {"orderby": "bogus"},
              {"sub_type": ["Report"]}, {"source_names": ["United Nations (UN)"]},
              {"dimensions": ["SEX"]}, {"topic_ids": ["P4_000040"]}, {"vocabulary_names": ["x"]}]:
    k = "_".join(extra)
    r = call(f"search_opt_{k}", "POST", "/search", json_body={**S, "query_string": "population", "items_per_page": 2, **extra})
    print(f"  /search +{extra}: HTTP {r['status']} count={cnt(r)}",
          (json.dumps(r['_full'])[:200] if r['status'] >= 400 else [x.get('idno') for x in r['_full'].get('results', [])]))
r = call("search_multi_dc", "POST", "/search", json_body={**S, "data_classification": ["public", "internal"], "query_string": "population", "items_per_page": 1})
print("  dc [public, internal]:", r["status"], cnt(r))
r = call("search_items_big", "POST", "/search", json_body={**S, "query_string": "population", "items_per_page": 1000})
print("  items_per_page 1000:", r["status"], cnt(r), "returned", len(r["_full"].get("results", [])) if isinstance(r["_full"], dict) else r["_full"])
r = call("search_items_neg", "POST", "/search", json_body={**S, "items_per_page": -1})
print("  items_per_page -1:", r["status"], json.dumps(r["_full"])[:200])

# ---- /public_data360_search
run("pub_ok", "/public_data360_search", {"query_string": "population", "items_per_page": 2}, maxd=1)
for extra in [{"generic_filter": "type eq 'indicator'"}, {"generic_filter": "bogus filter"},
              {"exclude": [{"idno": IND}]}, {"types": ["indicator"]}, {"orderby": "name asc"}]:
    k = "_".join(extra)
    r = call(f"pub_opt_{k}", "POST", "/public_data360_search", json_body={"query_string": "population", "items_per_page": 2, **extra})
    print(f"  /public +{extra}: HTTP {r['status']} count={cnt(r)}",
          (json.dumps(r['_full'])[:250] if r['status'] >= 400 else [x.get('idno') for x in r['_full'].get('results', [])]))

# ---- the rest
run("suggester_ok", "/suggester", {"site": "data360", "partial_string": "popul", "num_entities": 3})
run("suggester_dc", "/suggester", {**S, "partial_string": "popul", "types": ["indicator"], "num_entities": 3}, maxd=1)
run("ymal_ok", "/you_might_also_like", {**S, "entity_name": "Population, total", "items_per_page": 3}, maxd=2)
run("ymal_no_entity", "/you_might_also_like", {**S, "items_per_page": 2}, maxd=1)
run("gebi_ok", "/get_entities_by_id", {**S, "entity_ids": [IND, "WB_WDI_NY_GDP_MKTP_CD"], "fields": ["idno", "name", "type"]})
run("gebi_unknown", "/get_entities_by_id", {**S, "entity_ids": ["NOPE_XYZ"], "fields": ["idno"]})
run("gebi_bad_field", "/get_entities_by_id", {**S, "entity_ids": [IND], "fields": ["no_such_field"]})
run("ec_ok", "/entity_count", S)
run("ec_topics", "/entity_count", {**S, "include_topic_counts": True}, maxd=2)
run("ec_econ", "/entity_count", {**S, "economy_codes": ["IND"], "types": ["indicator"]}, maxd=2)
run("ebett_ok", "/entities_by_economy_topic_tag", {**S, "types": ["indicator"], "economy_codes": ["IND"], "items_per_page": 2})
run("ebett_tag", "/entities_by_economy_topic_tag", {**S, "types": ["indicator"], "tag_group_to_ids": {"feature-topic-profile": ["P4_000040"]}, "items_per_page": 2}, maxd=1)
run("topics_ok", "/list_topics", S)
run("ea_ok", "/economy_analytics", {**S, "economy_codes": ["IND"], "child_items_per_page": 2})
run("ef_ok", "/economy_factsheets", {**S, "economy_codes": ["IND"], "items_per_page": 2})
