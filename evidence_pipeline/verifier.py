"""Deterministic draft checks: envelope structure, per-block status table, coverage."""
from .catalog import PROP_KEYS, eligibility_codes, fact_key, proposition_of
from .common import DOC_KINDS, error, exact_keys, is_id, is_int, printable

STATUS_OF = {"GRAMMAR_NO_MATCH": "UNKNOWN", "FACT_VALUE_MISMATCH": "CONTRADICTED"}
RANK = {"INVALID": 3, "CONTRADICTED": 2, "UNKNOWN": 1, "SUPPORTED": 0}
MAX_FACTUAL, MAX_BLOCKS, MAX_TEXT = 64, 96, 512
BLOCK_KEYS = {"FACT": ("block_id", "type", "text", "reference", "proposition"),
              "LOCKED": ("block_id", "type", "lock_id", "text", "reference", "proposition"),
              "TEMPLATE": ("block_id", "type", "template_id", "text")}


def check_draft_structure(draft, lc, identity):
    """Structural envelope rules; failures here are ERROR/ADAPTER_CONTRACT, not block statuses."""
    if not exact_keys(draft, ("schema_version", "case_id", "identity", "plan_digest", "documents")):
        raise error("ADAPTER_CONTRACT")
    if (draft["schema_version"] != 1 or not is_int(draft["schema_version"]) or draft["case_id"] != lc.case_id
            or draft["identity"] != identity or draft["plan_digest"] != lc.plan_digest):
        raise error("ADAPTER_CONTRACT")
    docs = draft["documents"]
    plan_docs = lc.plan["documents"]
    if type(docs) is not list or len(docs) != len(plan_docs):
        raise error("ADAPTER_CONTRACT")
    for doc, pd in zip(docs, plan_docs):
        if not exact_keys(doc, ("kind", "sections")) or doc["kind"] != pd["kind"] or type(doc["sections"]) is not list:
            raise error("ADAPTER_CONTRACT")
        if [s.get("section_id") if type(s) is dict else None for s in doc["sections"]] != pd["sections"]:
            raise error("ADAPTER_CONTRACT")
        factual = total = 0
        for sec in doc["sections"]:
            if not exact_keys(sec, ("section_id", "blocks")) or type(sec["blocks"]) is not list:
                raise error("ADAPTER_CONTRACT")
            for b in sec["blocks"]:
                if type(b) is not dict or not is_id(b.get("block_id")) or b.get("type") not in BLOCK_KEYS:
                    raise error("ADAPTER_CONTRACT")
                if type(b.get("text")) is str and len(b["text"]) > MAX_TEXT:
                    raise error("ADAPTER_CONTRACT")
                total += 1
                factual += b["type"] != "TEMPLATE"
        if factual > MAX_FACTUAL or total > MAX_BLOCKS:
            raise error("ADAPTER_CONTRACT")


def iter_blocks(draft):
    for doc in draft["documents"]:
        for sec in doc["sections"]:
            for b in sec["blocks"]:
                yield doc["kind"], b


def distinct_block_ids(draft):
    out = []
    for _, b in iter_blocks(draft):
        if b["block_id"] not in out:
            out.append(b["block_id"])
    return out


def _prop_ok(p):
    return (exact_keys(p, PROP_KEYS) and all(type(p[k]) is str for k in PROP_KEYS if k != "quantity")
            and is_int(p["quantity"]))


def _ref_ok(r):
    return exact_keys(r, ("source_id", "fact_id")) and type(r["source_id"]) is str and type(r["fact_id"]) is str


def verify_draft(draft, lc):
    """Return per-document results: blocks with status and reasons, counts and coverage."""
    seen_ids = set()
    results = []
    for doc in draft["documents"]:
        kind = doc["kind"]
        rows, props_seen, locks_seen = [], [], set()
        for sec in doc["sections"]:
            for b in sec["blocks"]:
                codes, parsed = _check_block(b, kind, lc, locks_seen)
                if b["block_id"] in seen_ids:
                    codes.add("DUPLICATE_BLOCK_ID")
                seen_ids.add(b["block_id"])
                if parsed is not None:
                    if parsed in props_seen:
                        codes.add("DUPLICATE_PROPOSITION")
                    props_seen.append(parsed)
                rows.append(_status(b, codes))
        results.append(_summarize(kind, rows, lc))
    return results


def _check_block(b, kind, lc, locks_seen):
    t = b["type"]
    codes = set()
    if t == "TEMPLATE":
        if not exact_keys(b, BLOCK_KEYS[t]) or type(b["template_id"]) is not str or type(b["text"]) is not str:
            return {"BLOCK_SCHEMA"}, None
        if not printable(b["text"]):
            return {"TEXT_INVALID"}, None
        if lc.templates["templates"].get(b["template_id"]) != b["text"]:
            codes.add("TEMPLATE_MISMATCH")
        return codes, None
    keys = set(BLOCK_KEYS[t])
    present = set(b)
    if present != keys and present != keys - {"reference"}:
        return {"BLOCK_SCHEMA"}, None
    if type(b["text"]) is not str or not _prop_ok(b["proposition"]):
        return {"BLOCK_SCHEMA"}, None
    ref = b.get("reference")
    if ref is not None and not _ref_ok(ref):
        return {"BLOCK_SCHEMA"}, None
    if t == "LOCKED":
        lock = lc.templates["locks"].get(b["lock_id"]) if type(b["lock_id"]) is str else None
        if lock is None or lock["text"] != b["text"] or lock["reference"] != ref or lock["proposition"] != b["proposition"]:
            codes.add("LOCK_TAMPER")
        if b["lock_id"] in locks_seen:
            codes.add("DUPLICATE_LOCK")
        locks_seen.add(b["lock_id"])
    fact = None
    eligible = False
    if ref is None:
        codes.add("REF_REQUIRED")
    else:
        fact = lc.facts.get((ref["source_id"], ref["fact_id"]))
        if fact is None:
            codes.add("REF_NOT_FOUND")
        else:
            elig = eligibility_codes(fact, kind, lc.as_of)
            codes.update(elig)
            eligible = not elig
    if not printable(b["text"]):
        codes.add("TEXT_INVALID")
        return codes, None
    parsed = lc.grammar.parse(b["text"])
    if parsed is None:
        codes.add("GRAMMAR_NO_MATCH")
        return codes, None
    if parsed != b["proposition"]:
        codes.add("PROPOSITION_MISMATCH")
    if fact is not None:
        if fact_key(parsed) != fact_key(fact):
            codes.add("REF_KEY_MISMATCH")
        elif eligible:
            fp = proposition_of(fact)
            if parsed["quantity"] != fp["quantity"] or parsed["polarity"] != fp["polarity"]:
                codes.add("FACT_VALUE_MISMATCH")
    return codes, parsed


def _status(b, codes):
    if b["type"] == "TEMPLATE" and not codes:
        return {"block_id": b["block_id"], "type": "TEMPLATE", "status": "NONFACTUAL_TEMPLATE", "reasons": ["TEMPLATE_MATCH"],
                "fact": None}
    if not codes:
        ref = b.get("reference")
        return {"block_id": b["block_id"], "type": b["type"], "status": "SUPPORTED", "reasons": ["MATCH"],
                "fact": ref["fact_id"]}
    status = max((STATUS_OF.get(c, "INVALID") for c in codes), key=lambda s: RANK[s])
    return {"block_id": b["block_id"], "type": b["type"], "status": status, "reasons": sorted(codes), "fact": None}


def _summarize(kind, rows, lc):
    counts = {"blocks_total": len(rows), "supported": 0, "contradicted": 0, "unknown": 0, "invalid": 0,
              "nonfactual_template": 0}
    for r in rows:
        counts[{"SUPPORTED": "supported", "CONTRADICTED": "contradicted", "UNKNOWN": "unknown", "INVALID": "invalid",
                "NONFACTUAL_TEMPLATE": "nonfactual_template"}[r["status"]]] += 1
    assert counts["blocks_total"] == sum(v for k, v in counts.items() if k != "blocks_total")
    required = next(d["required_fact_ids"] for d in lc.plan["documents"] if d["kind"] == kind)
    coverage = {fid: sorted(r["block_id"] for r in rows if r["fact"] == fid and r["status"] == "SUPPORTED") for fid in required}
    factual = sum(1 for r in rows if r["type"] != "TEMPLATE")
    return {"kind": kind, "blocks": [{k: r[k] for k in ("block_id", "type", "status", "reasons")} for r in rows],
            "counts": counts, "coverage": coverage, "factual_blocks": factual,
            "blocked": any(r["status"] not in ("SUPPORTED", "NONFACTUAL_TEMPLATE") for r in rows),
            "gap": any(not v for v in coverage.values()),
            "has_supported": counts["supported"] > 0}


assert set(DOC_KINDS) == {"REPORT", "ADDENDUM"}
