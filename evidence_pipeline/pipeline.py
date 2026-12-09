"""Prepare and inspect: strict load, bounded scripted calls, checks, render, readback, commit."""
import json
import os
import sqlite3

from . import readback, render as renderer, store
from .adapters import STEP_ROLE, ScriptedAdapters
from .case import VERSIONS as CASE_VERSIONS, load_case
from .catalog import Builtins, is_hex64, load_grammar, validate_corpus
from .common import Fail, canonical, error, exact_keys, is_id, obj_hash, parse_date, printable, sha256
from .fsio import open_subdir, open_workspace, platform_supported
from .guard import GuardDenied
from .strictjson import JSONRejected, loads
from .transitions import Machine
from .verifier import check_draft_structure, distinct_block_ids, verify_draft

ENVELOPE_LIMIT = 1024 * 1024
PACKAGE_LIMIT = 2 * 1024 * 1024
FINDING_REASONS = ("UNSUPPORTED_CLAIM", "WORDING", "OTHER")
ENV_KEYS = ("schema_version", "role", "step", "identity", "case_id", "adapter_version", "bound_digest", "status", "payload")
CLAIM_BASIS = "conformity to the pinned synthetic catalog"


class Crash(BaseException):
    """Internal test injection only: simulates the process stopping at a chosen point."""


class Recorded(Exception):
    """A terminal outcome was committed in the same transaction as the attempt that caused it."""

    def __init__(self, value):
        super().__init__(value["reason"])
        self.value = value


class Hooks:
    """Internal test injection API. Inert by default; the CLI never sets any of these."""

    def __init__(self, **kw):
        self.builtins = None
        self.reserve_fails = False
        self.abort_after_reserve = None
        self.abort_before_commit = False
        self.adapter_wrapper = None
        self.renderer = None
        self.package_limit = PACKAGE_LIMIT
        self.export_writer = None
        self.export_close = None
        for k, v in kw.items():
            if not hasattr(self, k):
                raise AttributeError(k)
            setattr(self, k, v)


def result(outcome, reason, **kw):
    out = {"outcome": outcome, "reason": reason}
    out.update(kw)
    return out


def _walk_ascii(obj, path=()):
    """Envelope strings must be printable ASCII; block text is checked per block by the verifier."""
    if type(obj) is dict:
        for k, v in obj.items():
            if type(k) is not str or not printable(k):
                raise error("ADAPTER_CONTRACT")
            _walk_ascii(v, path + (k,))
    elif type(obj) is list:
        for v in obj:
            _walk_ascii(v, path)
    elif type(obj) is str and path != ("payload", "documents", "sections", "blocks", "text"):
        if not printable(obj):
            raise error("ADAPTER_CONTRACT")


def parse_envelope(raw, step, identity, lc, bound):
    """Return ('OK', payload) or ('TRANSIENT', None); raise ERROR/ADAPTER_CONTRACT otherwise."""
    try:
        env = loads(raw, ENVELOPE_LIMIT)
    except JSONRejected:
        raise error("ADAPTER_CONTRACT") from None
    if not exact_keys(env, ENV_KEYS):
        raise error("ADAPTER_CONTRACT")
    _walk_ascii(env)
    role = STEP_ROLE[step]
    version = lc.versions["author" if role == "AUTHOR" else "reviewer"]
    if (env["schema_version"] != 1 or type(env["schema_version"]) is not int or env["role"] != role
            or env["step"] != step or env["identity"] != identity or env["case_id"] != lc.case_id
            or env["adapter_version"] != version or env["bound_digest"] != bound):
        raise error("ADAPTER_CONTRACT")
    if env["status"] in ("TIMEOUT", "UNAVAILABLE"):
        if env["payload"] is not None:
            raise error("ADAPTER_CONTRACT")
        return "TRANSIENT", None
    if env["status"] != "OK" or type(env["payload"]) is not dict:
        raise error("ADAPTER_CONTRACT")
    return "OK", env["payload"]


def check_review(payload, draft, lc):
    """Validate the reviewer payload; return (verdict, sorted blocked ids)."""
    if not exact_keys(payload, ("decisions", "findings", "verdict")):
        raise error("ADAPTER_CONTRACT")
    ids = sorted(distinct_block_ids(draft))
    dec = payload["decisions"]
    if type(dec) is not list or not all(exact_keys(d, ("block_id", "decision")) for d in dec):
        raise error("ADAPTER_CONTRACT")
    if [d["block_id"] for d in dec] != ids or any(d["decision"] not in ("PASS", "BLOCK") for d in dec):
        raise error("ADAPTER_CONTRACT")
    fnd = payload["findings"]
    if type(fnd) is not list or len(fnd) > 64:
        raise error("ADAPTER_CONTRACT")
    known_facts = {fid for (_, fid) in lc.facts}
    per_block, keys = {}, []
    for f in fnd:
        if (not exact_keys(f, ("block_id", "reason", "severity", "fact_ids")) or f["block_id"] not in ids
                or f["reason"] not in FINDING_REASONS or f["severity"] not in ("INFO", "BLOCK")
                or type(f["fact_ids"]) is not list or not all(is_id(x) and x in known_facts for x in f["fact_ids"])
                or f["fact_ids"] != sorted(set(f["fact_ids"]))):
            raise error("ADAPTER_CONTRACT")
        per_block[f["block_id"]] = per_block.get(f["block_id"], 0) + 1
        keys.append((f["block_id"], f["reason"], f["severity"]))
    if any(n > 4 for n in per_block.values()) or keys != sorted(set(keys)):
        raise error("ADAPTER_CONTRACT")
    blocked = sorted({d["block_id"] for d in dec if d["decision"] == "BLOCK"} |
                     {f["block_id"] for f in fnd if f["severity"] == "BLOCK"})
    should = "PASS" if all(d["decision"] == "PASS" for d in dec) and not any(f["severity"] == "BLOCK" for f in fnd) else "BLOCK"
    if payload["verdict"] != should:
        raise error("ADAPTER_CONTRACT")
    return payload["verdict"], blocked


class Run:
    def __init__(self, conn, lc, hooks, resume):
        self.conn, self.lc, self.hooks, self.resume = conn, lc, hooks, resume
        self.id = lc.identity
        self.adapters = ScriptedAdapters(lc)
        self.calls = 0
        self.machine = Machine()

    # -- durable helpers ---------------------------------------------------
    def counters(self):
        return store.counters(self.conn, self.id)

    def terminal(self, status, reason, report=b"", text=b"", ir=b""):
        ctr = self.counters()
        store.tx(self.conn, lambda c: store.insert_outcome(c, self.id, self.lc.case_id, status, reason, ctr, report, text, ir))
        return result(status, reason, identity=self.id, counters=ctr, invocation_calls=self.calls)

    @staticmethod
    def retry_spent(c, identity):
        """The one shared retry is spent once the run flag is set or any transient or consumed attempt exists."""
        flag = c.execute("SELECT retry_used FROM runs WHERE identity=?", (identity,)).fetchone()[0]
        spent = c.execute("SELECT count(*) FROM attempts WHERE identity=? AND state IN ('TRANSIENT','CONSUMED')",
                          (identity,)).fetchone()[0]
        return flag == 1 or spent > 0

    def committed_failure(self):
        """Reason for a failed attempt that is durable without its terminal outcome (checkpoints from older builds)."""
        states = [s for (s,) in self.conn.execute("SELECT state FROM attempts WHERE identity=? ORDER BY seq", (self.id,))]
        if "GUARD" in states:
            return "GUARD_DENIED"
        if "CONTRACT" in states:
            return "ADAPTER_CONTRACT"
        if states.count("TRANSIENT") + states.count("CONSUMED") >= 2:
            return "ADAPTER_TRANSIENT_EXHAUSTED"
        return None

    def allowance(self):
        return self.lc.policy["allowance"]

    # -- entry ---------------------------------------------------------------
    def execute(self):
        existing = store.load_outcome(self.conn, self.id)
        if existing is not None:
            ctr = existing["counters"]
            if existing["status"] == "PACKAGE_VERIFIED":
                digest, _ = verify_package(self.conn, self.id, self.hooks.builtins or Builtins.load())
                return result("PACKAGE_VERIFIED", existing["reason"], identity=self.id, counters=ctr,
                              invocation_calls=0, manifest_digest=digest)
            return result(existing["status"], existing["reason"], identity=self.id, counters=ctr, invocation_calls=0)
        run = self.conn.execute("SELECT retry_used FROM runs WHERE identity=?", (self.id,)).fetchone()
        if run is not None:
            failed = self.committed_failure()
            if failed and self.resume:
                return self.terminal("ERROR", failed)
            unresolved = self.conn.execute("SELECT count(*) FROM attempts WHERE identity=? AND state='RESERVED'",
                                           (self.id,)).fetchone()[0]
            if unresolved:
                if not self.resume:
                    raise Fail("HOLD", "RESERVED_UNRESOLVED", terminal=False)
                if self.retry_spent(self.conn, self.id):
                    return self.terminal("HOLD", "RESUME_EXHAUSTED")

                def consume(c):
                    c.execute("UPDATE attempts SET state='CONSUMED' WHERE identity=? AND state='RESERVED'", (self.id,))
                    c.execute("UPDATE runs SET retry_used=1 WHERE identity=?", (self.id,))
                store.tx(self.conn, consume)
            elif not self.resume:
                raise Fail("HOLD", "INCOMPLETE_CHECKPOINT", terminal=False)
        else:
            store.tx(self.conn, lambda c: c.execute("INSERT INTO runs(identity, case_id, input_raw_sha256) VALUES(?,?,?)",
                                                    (self.id, self.lc.case_id, self.lc.raw_sha256)))
        try:
            return self.steps()
        except Recorded as rec:
            return rec.value
        except Fail as f:
            if not f.terminal:
                raise
            return self.terminal(f.outcome, f.reason)

    # -- calls -----------------------------------------------------------------
    def obtain(self, step, bound, request, validate):
        """Replay a committed response for this step, or reserve, call and record one."""
        for (seq, kind, size) in self.conn.execute("SELECT seq,typeof(response),length(response) FROM attempts WHERE "
                                                   "identity=? AND step=? AND state='OK' ORDER BY seq DESC LIMIT 1",
                                                   (self.id, step)).fetchall():
            if kind != "blob" or size > ENVELOPE_LIMIT:
                raise error("STORE_INTEGRITY")
            (resp,) = self.conn.execute("SELECT response FROM attempts WHERE identity=? AND seq=?", (self.id, seq)).fetchone()
            kind, payload = parse_envelope(bytes(resp), step, self.id, self.lc, bound)
            return validate(payload)
        while True:
            index = self.conn.execute("SELECT count(*) FROM attempts WHERE identity=? AND step=? AND state='TRANSIENT'",
                                      (self.id, step)).fetchone()[0]
            if self.hooks.reserve_fails:
                raise store.busy()

            def reserve(c):
                n = c.execute("SELECT count(*) FROM attempts WHERE identity=?", (self.id,)).fetchone()[0]
                if n >= self.allowance():
                    return None
                c.execute("INSERT INTO attempts(identity, seq, step, state) VALUES(?,?,?, 'RESERVED')", (self.id, n + 1, step))
                return n + 1
            seq = store.tx(self.conn, reserve)
            if seq is None:
                raise Fail("HOLD", "ALLOWANCE_EXHAUSTED")
            if self.hooks.abort_after_reserve == seq:
                raise Crash()

            def real_call():
                return self.adapters.call(step, request, index)
            try:
                raw = self.hooks.adapter_wrapper(step, index, real_call) if self.hooks.adapter_wrapper else real_call()
            except GuardDenied:
                self.calls += 1
                self.fail_attempt(seq, "GUARD", "GUARD_DENIED")
            except Exception:
                self.calls += 1
                self.fail_attempt(seq, "CONTRACT", "ADAPTER_CONTRACT")
            self.calls += 1
            try:
                kind, payload = parse_envelope(raw, step, self.id, self.lc, bound)
                value = validate(payload) if kind == "OK" else None
            except Fail as f:
                self.fail_attempt(seq, "CONTRACT", f.reason, f.outcome)
            if kind == "TRANSIENT":
                self.transient(seq)
                continue
            self.mark(seq, "OK", raw)
            return value

    def mark(self, seq, state, raw=None):
        store.tx(self.conn, lambda c: c.execute("UPDATE attempts SET state=?, response=? WHERE identity=? AND seq=?",
                                                (state, raw, self.id, seq)))

    def fail_attempt(self, seq, state, reason, outcome="ERROR"):
        """Record the failed attempt and its terminal outcome in one transaction, so resume never repeats the call."""
        def write(c):
            c.execute("UPDATE attempts SET state=?, response=NULL WHERE identity=? AND seq=?", (state, self.id, seq))
            ctr = store.counters(c, self.id)
            store.insert_outcome(c, self.id, self.lc.case_id, outcome, reason, ctr)
            return ctr
        ctr = store.tx(self.conn, write)
        raise Recorded(result(outcome, reason, identity=self.id, counters=ctr, invocation_calls=self.calls))

    def transient(self, seq):
        """Record a transient attempt and spend the shared retry in one transaction; a second one is terminal."""
        def write(c):
            spent = self.retry_spent(c, self.id)
            c.execute("UPDATE attempts SET state='TRANSIENT', response=NULL WHERE identity=? AND seq=?", (self.id, seq))
            if spent:
                ctr = store.counters(c, self.id)
                store.insert_outcome(c, self.id, self.lc.case_id, "ERROR", "ADAPTER_TRANSIENT_EXHAUSTED", ctr)
                return ctr
            c.execute("UPDATE runs SET retry_used=1 WHERE identity=?", (self.id,))
            return None
        ctr = store.tx(self.conn, write)
        if ctr is not None:
            raise Recorded(result("ERROR", "ADAPTER_TRANSIENT_EXHAUSTED", identity=self.id, counters=ctr,
                                  invocation_calls=self.calls))

    def author(self, step):
        req = {"identity": self.id, "bound_digest": self.lc.plan_digest}

        def validate(payload):
            check_draft_structure(payload, self.lc, self.id)
            return payload
        return self.obtain(step, self.lc.plan_digest, req, validate)

    def review(self, step, draft, ddigest):
        req = {"identity": self.id, "bound_digest": ddigest, "draft": draft}
        return self.obtain(step, ddigest, req, lambda p: check_review(p, draft, self.lc))

    # -- pipeline ----------------------------------------------------------------
    def steps(self):
        m = self.machine
        m.go("valid strict input and pinned corpus")
        draft = self.author("DRAFT")
        m.go("author returns a valid draft envelope")
        repair_used = False
        while True:
            ddigest = obj_hash(draft)
            docs = verify_draft(draft, self.lc)
            m.go("deterministic checks complete")
            verdict, blocked_ids = self.review("REREVIEW" if repair_used else "REVIEW", draft, ddigest)
            m.go("valid reviewer envelope")
            reason = self.block_reason(docs, verdict)
            if reason and not repair_used and self.adapters.has_repair():
                m.go("blocked, repair unused and available")
                draft = self.author("REPAIR")
                repair_used = True
                continue
            break
        report = self.report(docs, verdict, blocked_ids, repair_used, reason or "CHECKS_PASSED")
        ir = canonical(draft)
        if reason:
            m.go("blocked after repair or no repair")
            return self.terminal("HOLD", reason, canonical(report), b"", ir)
        render = self.hooks.renderer or renderer.render
        try:
            env = render(draft, self.id, self.lc.case_id, ddigest, self.lc.templates_digest)
            readback.check_render_envelope(env, draft, self.lc.templates, self.id, self.lc.case_id, ddigest,
                                           self.lc.templates_digest)
        except (readback.ReadbackError, KeyError, TypeError, ValueError, UnicodeError):
            raise error("RENDER_INTEGRITY") from None
        m.go("all checks pass, render and readback pass")
        report_bytes = canonical(report)
        if self.lc.addendum_state == "UNKNOWN":
            m.go("verified report committed, addendum unknown")
            return self.terminal("PARTIAL", "ADDENDUM_UNKNOWN", report_bytes, env["files"]["report.txt"], ir)
        files = dict(env["files"])
        files["report.json"] = report_bytes
        manifest = self.manifest(files, ir, docs)
        files["manifest.json"] = manifest
        if sum(len(v) for v in files.values()) > self.hooks.package_limit:
            raise error("OUTPUT_LIMIT")
        digest = sha256(manifest)
        ctr = self.counters()
        if self.hooks.abort_before_commit:
            raise Crash()

        def commit(c):
            store.insert_outcome(c, self.id, self.lc.case_id, "PACKAGE_VERIFIED", "VERIFIED", ctr, report_bytes, b"", ir)
            c.execute("INSERT INTO packages VALUES(?,?)", (self.id, digest))
            for name in sorted(files):
                c.execute("INSERT INTO package_files VALUES(?,?,?,?,?)",
                          (self.id, name, len(files[name]), sha256(files[name]), files[name]))
        store.tx(self.conn, commit)
        m.go("verified package committed")
        return result("PACKAGE_VERIFIED", "VERIFIED", identity=self.id, counters=ctr, invocation_calls=self.calls,
                      manifest_digest=digest)

    @staticmethod
    def block_reason(docs, verdict):
        if any(d["factual_blocks"] == 0 for d in docs):
            return "NO_FACTS"
        if any(d["gap"] for d in docs):
            return "COVERAGE_GAP"
        if any(d["blocked"] for d in docs):
            return "CONTENT_BLOCK"
        if verdict == "BLOCK":
            return "REVIEW_BLOCK"
        return None

    def report(self, docs, verdict, blocked_ids, repair_used, outcome_reason):
        return {"schema_version": 1, "identity": self.id, "case_id": self.lc.case_id, "as_of": self.lc.obj["as_of"],
                "addendum_state": self.lc.addendum_state, "claim_basis": CLAIM_BASIS,
                "documents": [{k: d[k] for k in ("kind", "blocks", "counts", "coverage")} for d in docs],
                "review": {"verdict": verdict, "blocked_block_ids": blocked_ids}, "repair_used": repair_used,
                "counters": self.counters(), "result": outcome_reason}

    def manifest(self, files, ir, docs):
        arts = [{"name": n, "length": len(files[n]), "sha256": sha256(files[n])} for n in sorted(files)]
        return canonical({"schema_version": 1, "identity": self.id, "case_id": self.lc.case_id,
                          "as_of": self.lc.obj["as_of"], "addendum_state": self.lc.addendum_state,
                          "versions": self.lc.versions, "digests": self.lc.digests, "sources": self.lc.sources,
                          "brief_hash": self.lc.brief_hash, "ir_hash": sha256(ir), "claim_basis": CLAIM_BASIS,
                          "coverage": {d["kind"]: d["coverage"] for d in docs}, "artifacts": arts})


MANIFEST_KEYS = ("schema_version", "identity", "case_id", "as_of", "addendum_state", "versions", "digests", "sources",
                 "brief_hash", "ir_hash", "claim_basis", "coverage", "artifacts")
VERSION_KEYS = ("policy", "corpus", "grammar", "templates", "scenario", "scenario_set", "renderer", "author", "reviewer")
DIGEST_KEYS = ("policy", "corpus", "grammar", "templates", "scenario", "scenario_set")
FIXED_VERSIONS = {"grammar": "grammar", "templates": "templates", "scenario_set": "scenarios", "renderer": "renderer",
                  "author": "author", "reviewer": "reviewer"}


def _strict_json(data):
    obj = loads(data, PACKAGE_LIMIT)
    if canonical(obj) != data:
        raise ValueError("not canonical")
    return obj


def check_manifest(m, identity, case_id, builtins):
    """Closed manifest schema, every pin recomputed from the built-in data, and the identity rebuilt from them."""
    if not exact_keys(m, MANIFEST_KEYS) or type(m["schema_version"]) is not int or m["schema_version"] != 1:
        raise ValueError("schema")
    if m["identity"] != identity or m["case_id"] != case_id or parse_date(m["as_of"]) is None:
        raise ValueError("binding")
    if m["addendum_state"] not in ("REQUIRED", "NOT_REQUIRED") or m["claim_basis"] != CLAIM_BASIS:
        raise ValueError("fields")
    v, d = m["versions"], m["digests"]
    if not exact_keys(v, VERSION_KEYS) or not all(type(x) is str for x in v.values()):
        raise ValueError("versions")
    if not exact_keys(d, DIGEST_KEYS) or not all(is_hex64(x) for x in d.values()):
        raise ValueError("digests")
    if not all(is_hex64(m[k]) for k in ("brief_hash", "ir_hash")):
        raise ValueError("hashes")
    if any(v[k] != CASE_VERSIONS[name] for k, name in FIXED_VERSIONS.items()):
        raise ValueError("fixed versions")
    try:
        if builtins.pinned("policy", v["policy"])[1] != d["policy"]:
            raise ValueError("policy pin")
        metas, corpus_digest = builtins.corpus(v["corpus"])
        if corpus_digest != d["corpus"]:
            raise ValueError("corpus pin")
        if load_grammar(builtins, v["grammar"])[1] != d["grammar"]:
            raise ValueError("grammar pin")
        if builtins.pinned("templates", v["templates"])[1] != d["templates"]:
            raise ValueError("templates pin")
        scenarios, scen_digest = builtins.pinned("scenarios", v["scenario_set"])
    except Fail:
        raise ValueError("unknown pin") from None
    if scen_digest != d["scenario_set"] or v["scenario"] not in scenarios["scenarios"] \
            or obj_hash(scenarios["scenarios"][v["scenario"]]) != d["scenario"]:
        raise ValueError("scenario pin")
    if m["sources"] != [{"source_id": x["source_id"], "sha256": x["sha256"]} for x in metas]:
        raise ValueError("sources")
    rebuilt = obj_hash({"schema_version": 1, "case_id": case_id, "as_of": m["as_of"], "versions": v, "digests": d,
                        "corpus_manifest": metas, "brief_hash": m["brief_hash"], "addendum_state": m["addendum_state"]})
    if rebuilt != identity:
        raise ValueError("identity")


class _Reference:
    """The parts of a loaded case that verification needs, rebuilt from built-in data and the checked manifest."""


def reference_case(m, draft, builtins):
    """Rebuild the verification inputs for a stored package. The draft's plan digest must match the rebuilt plan."""
    lc = _Reference()
    lc.case_id = m["case_id"]
    lc.as_of = parse_date(m["as_of"])
    lc.grammar, _ = load_grammar(builtins, m["versions"]["grammar"])
    lc.templates, _ = builtins.pinned("templates", m["versions"]["templates"])
    policy, _ = builtins.pinned("policy", m["versions"]["policy"])
    metas, _ = builtins.corpus(m["versions"]["corpus"])
    raw = {x["source_id"]: builtins.corpus_bytes[(m["versions"]["corpus"], x["source_id"])] for x in metas}
    lc.facts = validate_corpus(metas, raw, lc.grammar, lc.as_of)
    kinds = ["REPORT"] + (["ADDENDUM"] if m["addendum_state"] == "REQUIRED" else [])
    docs = draft["documents"]
    if type(docs) is not list or len(docs) != len(kinds) or not exact_keys(m["coverage"], kinds):
        raise ValueError("draft documents")
    plan = {"documents": []}
    for kind, doc in zip(kinds, docs):
        sections = [sec["section_id"] for sec in doc["sections"]]
        it = iter(policy["documents"][kind]["sections"])
        if not all(type(x) is str and x in it for x in sections):
            raise ValueError("draft sections")
        plan["documents"].append({"kind": kind, "sections": sections, "required_fact_ids": sorted(m["coverage"][kind])})
    lc.plan = plan
    lc.plan_digest = obj_hash(plan)
    return lc


def expected_report(conn, identity, m, out, draft, builtins):
    """Verify the stored draft again and rebuild the report a successful run writes for it."""
    lc = reference_case(m, draft, builtins)
    check_draft_structure(draft, lc, identity)
    docs = verify_draft(draft, lc)
    if any(d["blocked"] or d["gap"] for d in docs):
        raise ValueError("draft no longer verifies")
    if {d["kind"]: d["coverage"] for d in docs} != m["coverage"]:
        raise ValueError("coverage")
    if out["counters"] != store.counters(conn, identity):
        raise ValueError("counters")
    repair_used = conn.execute("SELECT count(*) FROM attempts WHERE identity=? AND step='REPAIR' AND state='OK'",
                               (identity,)).fetchone()[0] > 0
    return canonical({"schema_version": 1, "identity": identity, "case_id": m["case_id"], "as_of": m["as_of"],
                      "addendum_state": m["addendum_state"], "claim_basis": CLAIM_BASIS,
                      "documents": [{k: d[k] for k in ("kind", "blocks", "counts", "coverage")} for d in docs],
                      "review": {"verdict": "PASS", "blocked_block_ids": []}, "repair_used": repair_used,
                      "counters": out["counters"], "result": "CHECKS_PASSED"})


def verify_package(conn, identity, builtins):
    """Full readback of a committed package; any mismatch is ERROR/STORE_INTEGRITY."""
    out = store.load_outcome(conn, identity)
    if out is None:
        raise error("UNKNOWN_IDENTITY")
    if out["status"] != "PACKAGE_VERIFIED":
        raise error("NOT_EXPORTABLE")
    try:
        row = conn.execute("SELECT manifest_digest FROM packages WHERE identity=?", (identity,)).fetchone()
        if row is None or out["reason"] != "VERIFIED" or out["text"] != b"":
            raise error("STORE_INTEGRITY")
        files = store.load_package_files(conn, identity)
        mbytes = files.get("manifest.json")
        if mbytes is None or sha256(mbytes) != row[0]:
            raise error("STORE_INTEGRITY")
        m = _strict_json(mbytes)
        check_manifest(m, identity, out["case_id"], builtins)
        required = {"manifest.json", "report.json", "report.txt"} | ({"addendum.txt"} if m["addendum_state"] == "REQUIRED" else set())
        if set(files) != required:
            raise error("STORE_INTEGRITY")
        others = {n: d for n, d in files.items() if n != "manifest.json"}
        want = [{"name": n, "length": len(d), "sha256": sha256(d)} for n, d in sorted(others.items())]
        if m["artifacts"] != want or sha256(out["ir"]) != m["ir_hash"] or others["report.json"] != out["report"]:
            raise error("STORE_INTEGRITY")
        ir = _strict_json(out["ir"])
        if others["report.json"] != expected_report(conn, identity, m, out, ir, builtins):
            raise error("STORE_INTEGRITY")
        templates, _ = builtins.pinned("templates", m["versions"]["templates"])
        readback.check_text_files({n: d for n, d in others.items() if n.endswith(".txt")}, ir, templates)
    except Fail as f:
        if f.reason == "STORE_INTEGRITY":
            raise
        raise error("STORE_INTEGRITY") from None
    except (readback.ReadbackError, JSONRejected, KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise error("STORE_INTEGRITY") from None
    return row[0], files


def verify_partial(out, builtins):
    try:
        ir = json.loads(out["ir"].decode("ascii"))
        report = json.loads(out["report"].decode("ascii"))
        templates, _ = builtins.pinned("templates", "t1")
        readback.check_text_files({"report.txt": out["text"]}, ir, templates)
        if report.get("identity") is None:
            raise ValueError()
    except (readback.ReadbackError, KeyError, TypeError, ValueError, AttributeError):
        raise error("STORE_INTEGRITY") from None


def prepare(ws_path, case_name, resume=False, hooks=None):
    hooks = hooks or Hooks()
    if not platform_supported():
        return result("ERROR", "UNSUPPORTED_PLATFORM")
    builtins = hooks.builtins or Builtins.load()
    lc = None
    try:
        ws_fd = open_workspace(ws_path)
    except Fail as f:
        return result(f.outcome, f.reason)
    try:
        lc = load_case(ws_fd, case_name, builtins)
        hooks.builtins = builtins
        locks_fd = open_subdir(ws_fd, "locks", "ERROR", create=True)
        try:
            lock = store.Lock(locks_fd, lc.identity + ".lock")
            try:
                conn = store.open_store(ws_fd, ws_path)
                try:
                    return Run(conn, lc, hooks, resume).execute()
                finally:
                    conn.close()
            finally:
                lock.release()
        finally:
            os.close(locks_fd)
    except Fail as f:
        extra = {}
        if lc is not None:
            extra["identity"] = lc.identity
        return result(f.outcome, f.reason, **extra)
    except sqlite3.Error as exc:
        return store.db_failure(exc, lc.identity if lc else None)
    finally:
        os.close(ws_fd)


def inspect(ws_path, identity, hooks=None):
    hooks = hooks or Hooks()
    builtins = hooks.builtins or Builtins.load()
    if not is_hex64(identity):
        return result("ERROR", "UNKNOWN_IDENTITY")
    try:
        ws_fd = open_workspace(ws_path, outcome="ERROR")
    except Fail as f:
        return result(f.outcome, f.reason)
    try:
        if not store.store_exists(ws_fd):
            return result("ERROR", "UNKNOWN_IDENTITY", identity=identity)
        conn = store.open_store(ws_fd, ws_path, create=False)
        try:
            out = store.load_outcome(conn, identity)
            if out is None:
                run = conn.execute("SELECT 1 FROM runs WHERE identity=?", (identity,)).fetchone()
                if run is None:
                    return result("ERROR", "UNKNOWN_IDENTITY", identity=identity)
                return result("HOLD", "INCOMPLETE_CHECKPOINT", identity=identity, exportable=False)
            if out["status"] == "PACKAGE_VERIFIED":
                digest, _ = verify_package(conn, identity, builtins)
                return result("PACKAGE_VERIFIED", out["reason"], identity=identity, counters=out["counters"],
                              manifest_digest=digest, exportable=True)
            if out["status"] == "PARTIAL":
                verify_partial(out, builtins)
            return result(out["status"], out["reason"], identity=identity, counters=out["counters"], exportable=False)
        finally:
            conn.close()
    except Fail as f:
        return result(f.outcome, f.reason, identity=identity)
    except sqlite3.Error as exc:
        return store.db_failure(exc, identity)
    finally:
        os.close(ws_fd)

