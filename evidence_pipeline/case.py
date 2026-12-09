"""Case loading: case directory, strict case schema, pinned corpus match, plan and identity."""
import os

from .catalog import eligibility_codes, load_grammar, validate_corpus
from .common import (BASENAME_RE, exact_keys, is_id, is_int, obj_hash, parse_date,
                     printable, rejected, sha256)
from .fsio import TooLarge, list_entries, open_subdir, read_file
from .strictjson import JSONRejected, loads

CASE_LIMIT = 64 * 1024
SOURCE_LIMIT = 64 * 1024
CASE_TOTAL_LIMIT = 1024 * 1024
TEXT_LIMIT = 4096
ADDENDUM_STATES = ("REQUIRED", "NOT_REQUIRED", "UNKNOWN")
CASE_KEYS = ("case_id", "schema_version", "as_of", "policy_version", "corpus_version", "brief", "manifest", "scenario_id")
MANIFEST_KEYS = ("source_id", "basename", "sha256", "origin", "as_of", "fact_schema_version")
VERSIONS = {"renderer": "r1", "author": "scripted-author-1", "reviewer": "scripted-reviewer-1", "grammar": "g1",
            "templates": "t1", "scenarios": "s1"}


def _walk_text(obj, path=()):
    """Every key and string must be printable ASCII; LF only in brief.untrusted_text."""
    if type(obj) is dict:
        for k, v in obj.items():
            if type(k) is not str or not printable(k):
                raise rejected("TEXT_INVALID")
            _walk_text(v, path + (k,))
    elif type(obj) is list:
        for v in obj:
            _walk_text(v, path)
    elif type(obj) is str:
        if not printable(obj, allow_lf=(path == ("brief", "untrusted_text"))):
            raise rejected("TEXT_INVALID")


def validate_case(obj):
    _walk_text(obj)
    if not exact_keys(obj, CASE_KEYS):
        raise rejected("INPUT_SCHEMA")
    if not (is_id(obj["case_id"]) and is_int(obj["schema_version"]) and obj["schema_version"] == 1
            and parse_date(obj["as_of"]) is not None and is_id(obj["policy_version"])
            and is_id(obj["corpus_version"]) and is_id(obj["scenario_id"])):
        raise rejected("INPUT_SCHEMA")
    man = obj["manifest"]
    if type(man) is not list or not man:
        raise rejected("INPUT_SCHEMA")
    if len(man) > 16:
        raise rejected("INPUT_LIMIT")
    seen_ids, seen_names = set(), set()
    for e in man:
        if not exact_keys(e, MANIFEST_KEYS):
            raise rejected("INPUT_SCHEMA")
        if not (is_id(e["source_id"]) and type(e["basename"]) is str and BASENAME_RE.fullmatch(e["basename"])
                and e["basename"] != "case.json" and type(e["sha256"]) is str and len(e["sha256"]) == 64
                and all(c in "0123456789abcdef" for c in e["sha256"]) and e["origin"] == "SYNTHETIC"
                and parse_date(e["as_of"]) is not None and is_int(e["fact_schema_version"])
                and e["fact_schema_version"] == 1):
            raise rejected("INPUT_SCHEMA")
        if e["source_id"] in seen_ids or e["basename"] in seen_names:
            raise rejected("INPUT_SCHEMA")
        seen_ids.add(e["source_id"])
        seen_names.add(e["basename"])
    b = obj["brief"]
    if not exact_keys(b, ("report", "addendum", "addendum_state", "untrusted_text")):
        raise rejected("INPUT_SCHEMA")
    if type(b["untrusted_text"]) is not str:
        raise rejected("INPUT_SCHEMA")
    if len(b["untrusted_text"]) > TEXT_LIMIT:
        raise rejected("INPUT_LIMIT")
    if b["addendum_state"] not in ADDENDUM_STATES:
        raise rejected("INPUT_SCHEMA")
    for name in ("report", "addendum"):
        d = b[name]
        if not exact_keys(d, ("sections", "required_fact_ids")):
            raise rejected("INPUT_SCHEMA")
        for k in ("sections", "required_fact_ids"):
            if type(d[k]) is not list or not all(is_id(x) for x in d[k]) or len(set(d[k])) != len(d[k]):
                raise rejected("INPUT_SCHEMA")
    if not b["report"]["sections"] or not b["report"]["required_fact_ids"]:
        raise rejected("INPUT_SCHEMA")
    if b["addendum_state"] == "REQUIRED":
        if not b["addendum"]["sections"] or not b["addendum"]["required_fact_ids"]:
            raise rejected("INPUT_SCHEMA")
    elif b["addendum"]["sections"] or b["addendum"]["required_fact_ids"]:
        raise rejected("INPUT_SCHEMA")
    return obj


class LoadedCase:
    pass


def load_case(ws_fd, case_name, builtins):
    """Load and validate one case directory. Raises Fail(REJECTED, ...) on any input defect."""
    if type(case_name) is not str or BASENAME_RE.fullmatch(case_name) is None:
        raise rejected("PATH_INVALID")
    cases_fd = open_subdir(ws_fd, "cases")
    try:
        case_fd = open_subdir(cases_fd, case_name)
    finally:
        os.close(cases_fd)
    try:
        entries = list_entries(case_fd)
        if any(kind == "OTHER" for kind in entries.values()):
            raise rejected("PATH_INVALID")
        if entries.get("case.json") != "FILE":
            raise rejected("CASE_FILE_SET")
        try:
            raw = read_file(case_fd, "case.json", CASE_LIMIT)
        except TooLarge:
            raise rejected("INPUT_LIMIT") from None
        except OSError:
            raise rejected("PATH_INVALID") from None
        try:
            obj = loads(raw, CASE_LIMIT)
        except JSONRejected as exc:
            raise rejected(exc.code) from None
        validate_case(obj)
        lc = LoadedCase()
        lc.raw_sha256 = sha256(raw)
        lc.obj = obj
        lc.as_of = parse_date(obj["as_of"])
        policy, policy_digest = builtins.pinned("policy", obj["policy_version"])
        metas, corpus_digest = builtins.corpus(obj["corpus_version"])
        scen_all, scen_file_digest = builtins.pinned("scenarios", VERSIONS["scenarios"])
        if obj["scenario_id"] not in scen_all["scenarios"]:
            raise rejected("UNKNOWN_SCENARIO")
        grammar, grammar_digest = load_grammar(builtins, VERSIONS["grammar"])
        templates, templates_digest = builtins.pinned("templates", VERSIONS["templates"])
        expected = {"case.json"} | {e["basename"] for e in obj["manifest"]}
        if set(entries) != expected:
            raise rejected("CASE_FILE_SET")
        by_id = {m["source_id"]: m for m in metas}
        if {e["source_id"] for e in obj["manifest"]} != set(by_id):
            raise rejected("CORPUS_DIGEST_MISMATCH")
        raw_sources, total = {}, len(raw)
        for e in obj["manifest"]:
            pinned_meta = by_id[e["source_id"]]
            if any(e[k] != pinned_meta[k] for k in ("basename", "sha256", "as_of", "fact_schema_version")):
                raise rejected("CORPUS_DIGEST_MISMATCH")
            try:
                data = read_file(case_fd, e["basename"], SOURCE_LIMIT)
            except TooLarge:
                raise rejected("INPUT_LIMIT") from None
            except OSError:
                raise rejected("PATH_INVALID") from None
            total += len(data)
            if total > CASE_TOTAL_LIMIT:
                raise rejected("INPUT_LIMIT")
            if sha256(data) != pinned_meta["sha256"] or data != builtins.corpus_bytes[(obj["corpus_version"], e["source_id"])]:
                raise rejected("CORPUS_DIGEST_MISMATCH")
            raw_sources[e["source_id"]] = data
        facts = validate_corpus(metas, raw_sources, grammar, lc.as_of)
        brief = obj["brief"]
        plan_docs = [("REPORT", brief["report"])]
        if brief["addendum_state"] == "REQUIRED":
            plan_docs.append(("ADDENDUM", brief["addendum"]))
        by_fact_id = {fid: (sid, f) for (sid, fid), f in facts.items()}
        plan = {"documents": []}
        for kind, d in plan_docs:
            allowed = policy["documents"][kind]["sections"]
            it = iter(allowed)
            if not all(s in it for s in d["sections"]):
                raise rejected("INPUT_SCHEMA")
            for fid in d["required_fact_ids"]:
                if fid not in by_fact_id or eligibility_codes(by_fact_id[fid][1], kind, lc.as_of):
                    raise rejected("INPUT_SCHEMA")
            plan["documents"].append({"kind": kind, "sections": list(d["sections"]),
                                      "required_fact_ids": sorted(d["required_fact_ids"])})
        brief_canon = {"report": {"sections": brief["report"]["sections"],
                                  "required_fact_ids": sorted(brief["report"]["required_fact_ids"])},
                       "addendum": {"sections": brief["addendum"]["sections"],
                                    "required_fact_ids": sorted(brief["addendum"]["required_fact_ids"])},
                       "addendum_state": brief["addendum_state"], "untrusted_text_sha256": sha256(brief["untrusted_text"].encode("ascii"))}
        lc.policy, lc.grammar, lc.templates, lc.facts, lc.plan = policy, grammar, templates, facts, plan
        lc.scenario = scen_all["scenarios"][obj["scenario_id"]]
        scenario_digest = obj_hash(lc.scenario)
        lc.case_id = obj["case_id"]
        lc.addendum_state = brief["addendum_state"]
        lc.plan_digest = obj_hash(plan)
        lc.brief_hash = obj_hash(brief_canon)
        lc.sources = [{"source_id": m["source_id"], "sha256": m["sha256"]} for m in metas]
        lc.versions = {"policy": obj["policy_version"], "corpus": obj["corpus_version"], "grammar": VERSIONS["grammar"],
                       "templates": VERSIONS["templates"], "scenario": obj["scenario_id"], "scenario_set": VERSIONS["scenarios"],
                       "renderer": VERSIONS["renderer"], "author": VERSIONS["author"], "reviewer": VERSIONS["reviewer"]}
        lc.digests = {"policy": policy_digest, "corpus": corpus_digest, "grammar": grammar_digest,
                      "templates": templates_digest, "scenario": scenario_digest, "scenario_set": scen_file_digest}
        lc.templates_digest = templates_digest
        lc.identity = obj_hash({"schema_version": 1, "case_id": lc.case_id, "as_of": obj["as_of"],
                                "versions": lc.versions, "digests": lc.digests, "corpus_manifest": metas,
                                "brief_hash": lc.brief_hash, "addendum_state": lc.addendum_state})
        return lc
    finally:
        os.close(case_fd)
