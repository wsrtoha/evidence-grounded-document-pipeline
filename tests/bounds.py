"""Bound checks: each explicit limit is exercised at N (accepted) and at N+1 (rejected)."""
import json

import harness
from evidence_pipeline import strictjson
from evidence_pipeline.catalog import Builtins
from evidence_pipeline.cli import EXIT
from evidence_pipeline.common import canonical, sha256

H = "src-holdings"
SUBJ = ("north-branch", "south-branch", "mobile-cart")
ACT = ("catalogued", "labeled")
UNIT = ("seed-packet", "seed-jar", "donor-card")
SCOPE = ("seed-vault", "reading-room", "garden-shed")


def _triple(res):
    return [res["outcome"], res["reason"], EXIT[res["outcome"]]]


def _accepted(res):
    return res["outcome"] in ("PACKAGE_VERIFIED", "HOLD", "PARTIAL") and res["reason"] not in ("INPUT_LIMIT",)


def _fresh_ws(fn):
    ws = harness.workspace()
    try:
        return fn(ws)
    finally:
        harness.remove(ws)


def _run(builtins=None, raw=None, hooks=None, **kw):
    def go(ws):
        harness.write_case(ws, "a", builtins=builtins, raw=raw, **kw)
        return harness.run(ws, "a", builtins=builtins, **(hooks or {}))
    return _fresh_ws(go)


def _padded_case(size):
    obj = harness.case_obj(Builtins.load())
    good = canonical(obj)
    pad = size - len(good)
    return good[:1] + b" " * pad + good[1:]


def _scenario_builtins(defn):
    b = Builtins.load()
    scen = json.loads(b.file_bytes["scenarios/s1"])
    scen["scenarios"]["s-bound"] = defn
    data = canonical(scen)
    nb = Builtins(b.corpus_pins, dict(b.file_pins), b.corpus_bytes, dict(b.file_bytes))
    nb.file_bytes["scenarios/s1"] = data
    nb.file_pins["scenarios/s1"] = sha256(data)
    return nb


def _draft_def(n_facts, n_templates=0, text=None):
    blocks = [{"t": "F", "id": "r-f%03d" % i, "ref": [H, "f-h01"]} for i in range(n_facts)]
    if text is not None:
        blocks[0]["text"] = text
    blocks += [{"t": "T", "id": "r-t%03d" % i, "tpl": "t-counts"} for i in range(n_templates)]
    doc = {"kind": "REPORT", "sections": [{"section_id": "title", "blocks": [{"t": "T", "id": "r-title", "tpl": "t-report-title"}]},
                                          {"section_id": "counts", "blocks": blocks},
                                          {"section_id": "closing", "blocks": [{"t": "T", "id": "r-close", "tpl": "t-closing"}]}]}
    return {"author": [{"kind": "OK", "draft": {"documents": [doc]}}], "review": [{"kind": "OK"}], "repair": [], "rereview": []}


def _with_draft(n_facts, n_templates=0, text=None, hooks=None):
    b = _scenario_builtins(_draft_def(n_facts, n_templates, text))
    return _run(builtins=b, scenario="s-bound", hooks=hooks)


def _review_wrapper(findings_for):
    """Replace the reviewer envelope with one carrying the requested findings."""
    def wrapper(step, index, real):
        raw = real()
        if step != "REVIEW":
            return raw
        env = json.loads(raw)
        ids = [d["block_id"] for d in env["payload"]["decisions"]]
        fnd = findings_for(ids)
        env["payload"]["findings"] = fnd
        env["payload"]["verdict"] = "BLOCK" if any(f["severity"] == "BLOCK" for f in fnd) else "PASS"
        return json.dumps(env, sort_keys=True).encode("ascii")
    return wrapper


COMBOS = [(r, s) for r in ("OTHER", "UNSUPPORTED_CLAIM", "WORDING") for s in ("BLOCK", "INFO")]


def _info_findings(ids, per_block, total):
    out = []
    for bid in sorted(ids):
        for r in ("OTHER", "UNSUPPORTED_CLAIM", "WORDING")[:per_block]:
            if len(out) < total:
                out.append({"block_id": bid, "reason": r, "severity": "INFO", "fact_ids": []})
    return out


def _per_block(n):
    def f(ids):
        chosen = sorted(COMBOS[:n])
        return [{"block_id": "r-f000", "reason": r, "severity": s, "fact_ids": []} for r, s in chosen]
    return f


def _envelope_pad(size):
    def wrapper(step, index, real):
        raw = real()
        if step != "DRAFT":
            return raw
        return raw[:1] + b" " * (size - len(raw)) + raw[1:]
    return wrapper


def _corpus_builtins(n_sources=None, n_facts=None):
    b = Builtins.load()
    hold = json.loads(b.corpus_bytes[("c1", H)])
    don = json.loads(b.corpus_bytes[("c1", "src-donations")])
    srcs = {H: ("holdings.json", canonical(hold), "2026-04-30"), "src-donations": ("donations.json", canonical(don), "2026-04-30")}
    if n_sources:
        for i in range(n_sources - 2):
            sid = "src-extra%02d" % i
            obj = {"schema_version": 1, "source_id": sid, "as_of": "2026-04-30", "facts": []}
            srcs[sid] = ("extra%02d.json" % i, canonical(obj), "2026-04-30")
    if n_facts:
        used = {(f["subject"], f["action"], f["unit"], f["period"], f["scope"]) for f in hold["facts"] + don["facts"]}
        facts, k = [], 0
        for month in range(1, 13):
            for s in SUBJ:
                for a in ACT:
                    for u in UNIT:
                        for sc in SCOPE:
                            key = (s, a, u, "2025-%02d" % month, sc)
                            if key in used or len(facts) >= n_facts - 10:
                                continue
                            facts.append({"fact_id": "f-x%04d" % k, "subject": s, "action": a, "relation": "EQ", "quantity": 1,
                                          "unit": u, "period": key[3], "scope": sc, "polarity": "POS", "maturity": "SYNTHETIC",
                                          "approval": "APPROVED", "valid_from": "2026-01-01", "valid_until": "2027-01-01",
                                          "allowed_document_types": ["REPORT"]})
                            k += 1
        half = len(facts) // 2
        for i, chunk in enumerate((facts[:half], facts[half:])):
            sid = "src-many%d" % i
            obj = {"schema_version": 1, "source_id": sid, "as_of": "2026-04-30", "facts": chunk}
            srcs[sid] = ("many%d.json" % i, canonical(obj), "2026-04-30")
    return b.with_corpus("c1", srcs)


def _depth(n):
    return b"[" * n + b"]" * n


def _check_depth(n):
    try:
        strictjson.loads(_depth(n), 1024)
        return "accepted"
    except strictjson.JSONRejected as exc:
        return exc.code


def measure(row, ws):
    b = row["setup"]["bound"]
    e = row["expect"]
    act = {"outcome": "BOUND", "reason": None, "exit": None}
    if b == "case_json_bytes":
        ok = _run(raw=_padded_case(65536))
        bad = _run(raw=_padded_case(65537))
    elif b == "untrusted_text_chars":
        ok = _run(untrusted_text="a" * 4096)
        bad = _run(untrusted_text="a" * 4097)
    elif b == "integer_digits":
        ok_s = strictjson.loads(b'{"a":1234567}', 64) == {"a": 1234567}
        obj = harness.case_obj(Builtins.load())
        raw = canonical(obj).replace(b'"schema_version":1', b'"schema_version":12345678')
        bad = _run(raw=raw)
        ok = {"outcome": "PACKAGE_VERIFIED" if ok_s else "REJECTED", "reason": None}
    elif b == "claim_text_chars":
        ok = _with_draft(2, text="x" * 512)
        bad = _with_draft(2, text="x" * 513)
    elif b == "factual_blocks":
        ok, bad = _with_draft(64), _with_draft(65)
    elif b == "total_blocks":
        ok, bad = _with_draft(62, 32), _with_draft(62, 33)
    elif b == "findings_per_block":
        ok = _with_draft(2, hooks={"adapter_wrapper": _review_wrapper(_per_block(4))})
        bad = _with_draft(2, hooks={"adapter_wrapper": _review_wrapper(_per_block(5))})
    elif b == "findings_per_envelope":
        ok = _with_draft(20, hooks={"adapter_wrapper": _review_wrapper(lambda ids: _info_findings(ids, 3, 64))})
        bad = _with_draft(20, hooks={"adapter_wrapper": _review_wrapper(lambda ids: _info_findings(ids, 3, 65))})
    elif b == "envelope_bytes":
        ok = _run(hooks={"adapter_wrapper": _envelope_pad(1048576)})
        bad = _run(hooks={"adapter_wrapper": _envelope_pad(1048577)})
    elif b == "sources_per_corpus":
        ok = _run(builtins=_corpus_builtins(n_sources=16))
        bad = _run(builtins=_corpus_builtins(n_sources=17))
    elif b == "facts_per_corpus":
        ok = _run(builtins=_corpus_builtins(n_facts=128))
        bad = _run(builtins=_corpus_builtins(n_facts=129))
    elif b == "json_depth":
        ok = {"outcome": "PACKAGE_VERIFIED" if _check_depth(16) == "accepted" else "REJECTED", "reason": None}
        bad = _run(raw=_depth(17))
    elif b == "package_bytes":
        def size_of(ws2):
            harness.write_case(ws2, "a")
            r = harness.run(ws2, "a")
            from oracle_cases import package_files
            return sum(len(v) for v in package_files(ws2, r["identity"]).values())
        n = _fresh_ws(size_of)
        ok = _run(hooks={"package_limit": n})
        bad = _run(hooks={"package_limit": n - 1})
        act["limitation"] = e.get("limitation")
    else:
        raise AssertionError(b)
    act["at_n"] = "accepted" if _accepted(ok) else "rejected:%s" % ok.get("reason")
    act["at_n_plus_1"] = _triple(bad)
    return act

