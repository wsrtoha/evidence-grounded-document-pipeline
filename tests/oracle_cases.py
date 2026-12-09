"""Measured outcomes for every row of tests/oracle_expected.json.

run_case(row) returns a dict with exactly the keys the row expects, measured from the code under
test. Labels: IN_PROCESS (library call), INJECTED (internal injection API), REAL_PROCESS (a real
subprocess of the CLI or of a test driver), CI_GATE (repository gate).
"""
import contextlib
import json
import os
import signal
import sqlite3
import subprocess
import sys

import harness
from evidence_pipeline import exporter, pipeline, store
from evidence_pipeline.case import load_case
from evidence_pipeline.catalog import Builtins
from evidence_pipeline.cli import EXIT
from evidence_pipeline.common import canonical, sha256
from evidence_pipeline.fsio import open_workspace

REPO = harness.REPO
DRIVERS = os.path.join(REPO, "tests", "drivers")
ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C"}


# -- helpers -----------------------------------------------------------------------------------
def ctr_list(c):
    return [c["reserved"], c["attempted"], c["completed"]] if c else [0, 0, 0]


@contextlib.contextmanager
def db(ws):
    """Test-side direct store access (tamper and counter checks); always closed."""
    conn = sqlite3.connect(os.path.join(ws, "store.sqlite3"))
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def write_bytes(path, data):
    with open(path, "wb") as fh:
        fh.write(data)


def db_counters(ws, identity):
    with db(ws) as conn:
        rows = conn.execute("SELECT state FROM attempts WHERE identity=?", (identity,)).fetchall()
    states = [r[0] for r in rows]
    return [len(states), sum(s in ("OK", "TRANSIENT", "CONTRACT", "GUARD") for s in states), states.count("OK")]


def package_files(ws, identity):
    if not os.path.exists(os.path.join(ws, "store.sqlite3")):
        return {}
    with db(ws) as conn:
        return {n: bytes(d) for n, d in conn.execute("SELECT name, data FROM package_files WHERE identity=?", (identity,))}


def stored_report(ws, identity):
    files = package_files(ws, identity)
    if "report.json" in files:
        return json.loads(files["report.json"])
    with db(ws) as conn:
        row = conn.execute("SELECT report FROM outcomes WHERE identity=?", (identity,)).fetchone()
    return json.loads(bytes(row[0])) if row and row[0] else None


def claims_of(report):
    out = {}
    for doc in report["documents"]:
        ids = [b["block_id"] for b in doc["blocks"]]
        seen = {}
        for b in doc["blocks"]:
            seen[b["block_id"]] = seen.get(b["block_id"], 0) + 1
            key = b["block_id"] if ids.count(b["block_id"]) == 1 else "%s@%d" % (b["block_id"], seen[b["block_id"]])
            out[key] = [b["status"], b["reasons"]]
    return out


def unlock_db(ws):
    with db(ws) as conn:
        for t in ("outcomes", "packages", "files"):
            conn.execute("DROP TRIGGER IF EXISTS %s_no_update" % t)
            conn.execute("DROP TRIGGER IF EXISTS %s_no_delete" % t)


def measure(row, ws, res, label_extra=None):
    """Shape the standard measured fields for a prepare result."""
    e = row["expect"]
    act = {"outcome": res["outcome"], "reason": res["reason"], "exit": EXIT[res["outcome"]]}
    ident = res.get("identity")
    if "counters" in e:
        act["counters"] = db_counters(ws, ident) if ident and os.path.exists(os.path.join(ws, "store.sqlite3")) else [0, 0, 0]
    if "files" in e:
        act["files"] = sorted(package_files(ws, ident)) if ident else []
    if "claims" in e:
        rep = stored_report(ws, ident) if ident else None
        got = claims_of(rep) if rep else {}
        act["claims"] = {k: got.get(k) for k in e["claims"]}
    return act


def builtins_with_corpus(mutation):
    b = Builtins.load()
    hold = json.loads(b.corpus_bytes[("c1", "src-holdings")])
    don = json.loads(b.corpus_bytes[("c1", "src-donations")])
    if mutation == "duplicate_key_neg":
        f = dict(hold["facts"][0], fact_id="f-h09", polarity="NEG", quantity=0)
        hold["facts"].append(f)
    elif mutation == "duplicate_fact_id":
        don["facts"].append(dict(hold["facts"][0]))
    elif mutation == "neg_quantity_3":
        hold["facts"][2]["quantity"] = 3
    return b.with_corpus("c1", {"src-holdings": ("holdings.json", canonical(hold), "2026-04-30"),
                                "src-donations": ("donations.json", canonical(don), "2026-04-30")})


def with_scenario(b, sid, definition):
    scen = json.loads(b.file_bytes["scenarios/s1"])
    scen["scenarios"][sid] = definition
    data = canonical(scen)
    nb = Builtins(b.corpus_pins, dict(b.file_pins), b.corpus_bytes, dict(b.file_bytes))
    nb.file_bytes["scenarios/s1"] = data
    nb.file_pins["scenarios/s1"] = sha256(data)
    return nb


def cli(ws, *args, preexec=None, stdout=subprocess.PIPE):
    return subprocess.run([sys.executable, "-m", "evidence_pipeline", "--workspace", ws] + list(args), cwd=REPO, env=ENV,
                          stdout=stdout, stderr=subprocess.PIPE, timeout=120, preexec_fn=preexec)


def identity_of(ws, name, b=None):
    fd = open_workspace(ws)
    try:
        return load_case(fd, name, b or Builtins.load()).identity
    finally:
        os.close(fd)


def simple(row, ws, **setup):
    s = dict(row["setup"], **setup)
    kw = {k: s[k] for k in ("as_of", "policy", "corpus", "scenario", "addendum_state", "required", "addendum_required",
                            "untrusted_text", "reorder") if k in s}
    harness.write_case(ws, "a", **kw)
    return harness.run(ws, "a")


# -- handlers ------------------------------------------------------------------------------------
def h_default(row, ws):
    e = row["expect"]
    if "same_identity_and_bytes" in e:
        return h_reorder(row, ws)
    res = simple(row, ws)
    act = measure(row, ws, res)
    if "coverage" in e:
        rep = stored_report(ws, res["identity"])
        act["coverage"] = {d["kind"]: d["coverage"] for d in rep["documents"]}
    if "report_line" in e:
        text = package_files(ws, res["identity"])["report.txt"].decode("ascii").split("\n")
        act["report_line"] = e["report_line"] if e["report_line"] in text else None
    if "export" in e:
        ex = exporter.export(ws, res["identity"], "out")
        act["export"] = [ex["outcome"], ex["reason"], EXIT[ex["outcome"]]]
    return act


def h_reorder(row, ws):
    """Same case content with the source manifest and required-fact set in another order."""
    s = row["setup"]
    harness.write_case(ws, "plain", scenario=s["scenario"], required=s["required"])
    harness.write_case(ws, "reordered", scenario=s["scenario"], required=s["required"], reorder=True)
    r1 = harness.run(ws, "plain")
    act = measure(row, ws, r1)
    bytes1 = package_files(ws, r1["identity"])
    r2 = harness.run(ws, "reordered")
    act["same_identity_and_bytes"] = r2["identity"] == r1["identity"] and package_files(ws, r2["identity"]) == bytes1
    act["second_invocation_calls"] = r2["invocation_calls"]
    return act


def h_corpus_mutation(row, ws):
    b = builtins_with_corpus(row["setup"]["corpus_mutation"])
    harness.write_case(ws, "a", builtins=b)
    res = harness.run(ws, "a", builtins=b)
    act = measure(row, ws, res)
    act["counters"] = [0, 0, 0] if not os.path.exists(os.path.join(ws, "store.sqlite3")) else act["counters"]
    return act


def h_case_mutation(row, ws):
    m = row["setup"]["case_mutation"]
    b = Builtins.load()
    name = "a"
    obj = harness.case_obj(b)
    if m == "scenario_id_integer":
        obj["scenario_id"] = 7
    elif m == "decision_field":
        obj["decision"] = {"value": "ACCEPT"}
    elif m == "invalid_listed_basename":
        obj["manifest"][0]["basename"] = "Donations.json"
    d = harness.write_case(ws, name, obj=obj)
    if m == "changed_source_and_manifest":
        p = os.path.join(d, "holdings.json")
        data = read_bytes(p).replace(b'"quantity":12', b'"quantity":13')
        write_bytes(p, data)
        obj["manifest"] = [dict(e, sha256=sha256(data)) if e["basename"] == "holdings.json" else e for e in obj["manifest"]]
        write_bytes(os.path.join(d, "case.json"), canonical(obj))
    elif m == "extra_source_file":
        write_bytes(os.path.join(d, "extra.json"), b"{}\n")
    elif m == "hidden_file":
        write_bytes(os.path.join(d, ".notes"), b"x\n")
    elif m == "subdirectory":
        os.mkdir(os.path.join(d, "sub"), 0o700)
    elif m == "symlink_entry":
        p = os.path.join(d, "holdings.json")
        os.rename(p, os.path.join(ws, "holdings-real.json"))
        os.symlink(os.path.join(ws, "holdings-real.json"), p)
    elif m == "case_dir_symlink":
        os.symlink(d, os.path.join(ws, "cases", "link"))
        name = "link"
    elif m == "traversal_case_name":
        name = "../cases/a"
    res = harness.run(ws, name)
    act = measure(row, ws, res)
    if "store_created" in row["expect"]:
        act["store_created"] = os.path.exists(os.path.join(ws, "store.sqlite3"))
    return act


def h_inject(row, ws):
    inj = row["setup"]["inject"]
    harness.write_case(ws, "a", scenario=row["setup"]["scenario"])
    if inj == "reserve_fails":
        res = harness.run(ws, "a", reserve_fails=True)
        act = measure(row, ws, res)
        with db(ws) as conn:
            act["terminal_record"] = conn.execute("SELECT count(*) FROM outcomes").fetchone()[0] > 0
        return act
    if inj == "abort_after_first_reserve":
        try:
            harness.run(ws, "a", abort_after_reserve=1)
        except pipeline.Crash:
            pass
        res = harness.run(ws, "a")
        act = measure(row, ws, res)
        act["restart_invocation_calls"] = res.get("invocation_calls", 0)
        return act
    if inj == "abort_before_commit":
        try:
            harness.run(ws, "a", abort_before_commit=True)
        except pipeline.Crash:
            pass
        res = harness.run(ws, "a")
        act = measure(row, ws, res)
        act["package_row"] = bool(package_files(ws, res["identity"]))
        r2 = harness.run(ws, "a", resume=True)
        act["resume"] = [r2["outcome"], EXIT[r2["outcome"]], r2.get("invocation_calls")]
        return act
    kind = inj[len("renderer_"):]

    def bad(draft, identity, case_id, ddigest, tdigest):
        from evidence_pipeline import render
        env = render.render(draft, identity, case_id, ddigest, tdigest)
        f = bytearray(env["files"]["report.txt"])
        if kind == "wrong_identity":
            env["identity"] = "0" * 64
        elif kind == "flipped_byte":
            f[0] ^= 0x01
        elif kind == "missing_byte":
            del f[5]
        elif kind == "non_ascii_byte":
            f[0] = 0xE9
        elif kind == "extra_lf":
            f += b"\n"
        elif kind == "wrong_heading":
            f = bytearray(bytes(f).replace(b"Seed Library Inventory Bulletin", b"Seed Library Inventory Bulletins"))
        env["files"]["report.txt"] = bytes(f)
        return env
    res = harness.run(ws, "a", renderer=bad)
    act = measure(row, ws, res)
    act["package_row"] = bool(package_files(ws, res["identity"]))
    return act


def h_sequence(row, ws):
    seq = row["setup"]["sequence"]
    if seq == "unknown_then_required_and_not_required":
        harness.write_case(ws, "u", addendum_state="UNKNOWN")
        harness.write_case(ws, "r", addendum_state="REQUIRED", scenario="s-addendum", addendum_required=["f-h08"])
        harness.write_case(ws, "n", addendum_state="NOT_REQUIRED")
        steps, ids, runs = [], [], []
        for name, st in (("u", "UNKNOWN"), ("r", "REQUIRED"), ("n", "NOT_REQUIRED")):
            r = harness.run(ws, name)
            runs.append(r)
            steps.append([st, r["outcome"], EXIT[r["outcome"]]])
            ids.append(r["identity"])
        again = harness.run(ws, "u")
        ex = exporter.export(ws, ids[0], "partial-out")
        unlock_db(ws)
        with db(ws) as conn:
            conn.execute("UPDATE outcomes SET text=? WHERE identity=?", (b"tampered\n", ids[0]))
        ins = pipeline.inspect(ws, ids[0])
        return {"outcome": runs[1]["outcome"], "reason": runs[1]["reason"], "exit": steps[1][2], "steps": steps, "distinct_identities": len(set(ids)),
                "partial_unchanged_unexportable": again["outcome"] == "PARTIAL" and again["invocation_calls"] == 0
                and ex["reason"] == "NOT_EXPORTABLE",
                "tampered_partial_inspect": [ins["outcome"], ins["reason"], EXIT[ins["outcome"]]]}
    if seq == "reuse_then_tamper":
        harness.write_case(ws, "a")
        r1 = harness.run(ws, "a")
        b1 = package_files(ws, r1["identity"])
        r2 = harness.run(ws, "a")
        act = measure(row, ws, r1)
        act["reuse_invocation_calls"] = r2["invocation_calls"] if package_files(ws, r2["identity"]) == b1 else None
        unlock_db(ws)
        with db(ws) as conn:
            conn.execute("UPDATE package_files SET data=? WHERE identity=? AND name='report.txt'", (b"x\n", r1["identity"]))
        r3 = harness.run(ws, "a")
        act["tampered"] = [r3["outcome"], r3["reason"], EXIT[r3["outcome"]]]
        return act
    if seq == "change_each_component":
        base = {"scenario": "s-clean"}
        variants = {"as_of": {"as_of": "2026-05-16"}, "scenario": {"scenario": "s-equiv"}, "policy": {"policy": "p1-a4"},
                    "brief_text": {"untrusted_text": "x"},
                    "addendum_state": {"addendum_state": "REQUIRED", "scenario": "s-addendum", "addendum_required": ["f-h08"]},
                    "corpus": {"corpus": "c2"}}
        harness.write_case(ws, "base", **base)
        r0 = harness.run(ws, "base")
        ids, ok = {r0["identity"]}, True
        for i, (name, kw) in enumerate(variants.items()):
            harness.write_case(ws, "v%d" % i, **dict(base, **kw))
            r = harness.run(ws, "v%d" % i)
            ok = ok and r["outcome"] == "PACKAGE_VERIFIED" and r["invocation_calls"] == 2
            ids.add(r["identity"])
        harness.write_case(ws, "badp", policy="p9")
        harness.write_case(ws, "bads", scenario="s-nope")
        rp, rs = harness.run(ws, "badp"), harness.run(ws, "bads")
        act = measure(row, ws, r0)
        act.update({"components": list(variants), "all_distinct": ok and len(ids) == 1 + len(variants),
                    "unknown_policy": [rp["outcome"], rp["reason"], EXIT[rp["outcome"]]],
                    "unknown_scenario": [rs["outcome"], rs["reason"], EXIT[rs["outcome"]]]})
        return act
    if seq == "update_delete_rejected":
        harness.write_case(ws, "a")
        r = harness.run(ws, "a")
        act = measure(row, ws, r)
        results = []
        for sql in ("UPDATE outcomes SET reason='X' WHERE identity=?", "DELETE FROM packages WHERE identity=?"):
            try:
                with db(ws) as conn:
                    conn.execute(sql, (r["identity"],))
                results.append(False)
            except sqlite3.IntegrityError:
                results.append(True)
        act["update_rejected"], act["delete_rejected"] = results
        return act
    if seq == "lock_held_by_other_process":
        harness.write_case(ws, "a")
        ident = identity_of(ws, "a")
        holder = subprocess.Popen([sys.executable, os.path.join(DRIVERS, "hold_lock.py"), ws, ident + ".lock"],
                                  stdout=subprocess.PIPE, env=ENV)
        try:
            assert holder.stdout.readline().strip() == b"READY"
            p = cli(ws, "prepare", "a")
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        out = json.loads(p.stdout)
        return {"outcome": out["outcome"], "reason": out["reason"], "exit": p.returncode}
    if seq in ("sigkill_after_reserve_then_restart_then_resume", "sigkill_on_second_author_call_then_resume"):
        harness.write_case(ws, "a", scenario=row["setup"]["scenario"])
        index = "0" if seq.startswith("sigkill_after") else "1"
        drv = subprocess.Popen([sys.executable, os.path.join(DRIVERS, "pause_driver.py"), ws, "a", "DRAFT", index],
                               stdout=subprocess.PIPE, cwd=REPO, env=ENV)
        try:
            assert drv.stdout.readline().strip() == b"READY"
            drv.send_signal(signal.SIGKILL)
            drv.wait(timeout=30)
        finally:
            drv.stdout.close()
        act = {}
        if seq.startswith("sigkill_after"):
            p1 = cli(ws, "prepare", "a")
            o1 = json.loads(p1.stdout)
            act["restart"] = [o1["outcome"], o1["reason"], p1.returncode]
        p2 = cli(ws, "prepare", "a", "--resume")
        o2 = json.loads(p2.stdout)
        act.update({"outcome": o2["outcome"], "reason": o2["reason"], "exit": p2.returncode,
                    "counters": db_counters(ws, o2["identity"])})
        if "files" in row["expect"]:
            act["files"] = sorted(package_files(ws, o2["identity"]))
        return act
    raise AssertionError(seq)


def h_export_writer(row, ws):
    kind = row["setup"]["export_writer"]
    harness.write_case(ws, "a")
    r = harness.run(ws, "a")
    writers = {"short_progress": lambda fd, v: os.write(fd, v[:3]), "zero": lambda fd, v: 0, "negative": lambda fd, v: -1,
               "noninteger": lambda fd, v: "3"}

    def close_fails(fd):
        os.close(fd)
        raise OSError("close failed")
    hooks = pipeline.Hooks(export_writer=writers.get(kind), export_close=close_fails if kind == "close_fails" else None)
    ex = exporter.export(ws, r["identity"], "out", hooks=hooks)
    entries = os.listdir(os.path.join(ws, "exports"))
    ins = pipeline.inspect(ws, r["identity"])
    outcome = ins["outcome"] if ex["outcome"] == "EXPORTED" else ex["outcome"]
    return {"outcome": outcome, "reason": ex["reason"], "exit": EXIT[ex["outcome"]],
            "temp_left": any(n.startswith(".export-") for n in entries), "package_still_verified": ins["outcome"] == "PACKAGE_VERIFIED"}


def h_export_mutation(row, ws):
    m = row["setup"]["export_mutation"]
    harness.write_case(ws, "a")
    r = harness.run(ws, "a")
    exports = os.path.join(ws, "exports")
    before = None
    if m == "exports_symlink":
        real = os.path.join(ws, "elsewhere")
        os.mkdir(real, 0o700)
        os.symlink(real, exports)
        before = sorted(os.listdir(real))
    else:
        os.mkdir(exports, 0o700)
        os.mkdir(os.path.join(exports, "out"), 0o700)
        if m == "nonempty_target":
            write_bytes(os.path.join(exports, "out", "keep.txt"), b"keep\n")
        before = sorted(os.listdir(os.path.join(exports, "out")))
    ex = exporter.export(ws, r["identity"], "out")
    if m == "exports_symlink":
        after, left = sorted(os.listdir(os.path.join(ws, "elsewhere"))), os.listdir(os.path.join(ws, "elsewhere"))
    else:
        after, left = sorted(os.listdir(os.path.join(exports, "out"))), os.listdir(exports)
    return {"outcome": ex["outcome"], "reason": ex["reason"], "exit": EXIT[ex["outcome"]], "target_unchanged": before == after,
            "temp_left": any(n.startswith(".export-") for n in left)}


def h_guard(row, ws):
    harness.write_case(ws, "a")
    p = subprocess.run([sys.executable, os.path.join(DRIVERS, "guard_driver.py"), ws, "a", row["setup"]["guarded_event"]],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=REPO, env=ENV, timeout=120)
    out = json.loads(p.stdout)
    return {"outcome": out["outcome"], "reason": out["reason"], "exit": EXIT[out["outcome"]],
            "counters": db_counters(ws, out["identity"])}


def h_cli_usage(row, ws):
    a = row["setup"]["cli"]
    argv = {"decide": ["decide", "0" * 64], "unknown_flag": ["prepare", "a", "--approve"], "missing_arg": ["export", "0" * 64]}[a]
    before = sorted(os.listdir(ws))
    p = cli(ws, *argv)
    ok = p.stdout == b"" and sorted(os.listdir(ws)) == before
    return {"outcome": "USAGE" if ok else "MUTATED", "reason": None, "exit": p.returncode}


def h_export_of(row, ws):
    st = row["setup"]["export_of"]
    if st == "UNKNOWN_IDENTITY":
        os.mkdir(os.path.join(ws, "exports"), 0o700)
        ident = "f" * 64
    else:
        kw = {"HOLD": {"required": ["f-h01", "f-h02"]}, "PARTIAL": {"addendum_state": "UNKNOWN"},
              "ERROR": {"scenario": "s-malformed"}}[st]
        harness.write_case(ws, "a", **kw)
        ident = harness.run(ws, "a")["identity"]
    ex = exporter.export(ws, ident, "out")
    return {"outcome": ex["outcome"], "reason": ex["reason"], "exit": EXIT[ex["outcome"]]}


def h_cli_flow(row, ws):
    harness.write_case(ws, "a")
    harness.write_case(ws, "u", addendum_state="UNKNOWN")
    p = cli(ws, "prepare", "a")
    o = json.loads(p.stdout)
    ident = o["identity"]
    act = {"outcome": o["outcome"], "reason": o["reason"], "exit": p.returncode, "counters": db_counters(ws, ident),
           "files": sorted(package_files(ws, ident))}
    pi = cli(ws, "inspect", ident)
    oi = json.loads(pi.stdout)
    act["inspect"] = [oi["outcome"], pi.returncode, oi.get("exportable")]
    pe = cli(ws, "export", ident, "out")
    oe = json.loads(pe.stdout)
    same = all(read_bytes(os.path.join(ws, "exports", "out", n)) == d for n, d in package_files(ws, ident).items())
    act["export"] = [oe["reason"] if same else "MISMATCH", pe.returncode]
    unlock_db(ws)
    with db(ws) as conn:
        conn.execute("UPDATE package_files SET data=? WHERE identity=? AND name='report.json'", (b"{}\n", ident))
    ti, te = cli(ws, "inspect", ident), cli(ws, "export", ident, "out2")
    act["tampered_inspect"] = [json.loads(ti.stdout)["reason"], ti.returncode]
    act["tampered_export"] = [json.loads(te.stdout)["reason"], te.returncode]
    pu = cli(ws, "prepare", "u")
    ou = json.loads(pu.stdout)
    pd = cli(ws, "inspect", ou["identity"])
    od = json.loads(pd.stdout)
    act["partial_inspect"] = [od["outcome"], pd.returncode, od.get("exportable")]
    return act


def h_stdio(row, ws):
    mode = row["setup"]["stdio"]
    harness.write_case(ws, "a")
    if mode == "stdin_closed":
        p = cli(ws, "prepare", "a", preexec=lambda: os.close(0))
        o = json.loads(p.stdout)
        return {"outcome": o["outcome"], "reason": o["reason"], "exit": p.returncode, "counters": db_counters(ws, o["identity"])}
    if mode == "stdout_closed":
        p = cli(ws, "prepare", "a", preexec=lambda: os.close(1), stdout=None)
    elif mode == "stdout_broken_pipe":
        proc = subprocess.Popen([sys.executable, "-m", "evidence_pipeline", "--workspace", ws, "prepare", "a"], cwd=REPO,
                                env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        proc.stdout.close()
        err = proc.stderr.read()
        proc.stderr.close()
        rc = proc.wait(timeout=120)
        return {"outcome": "IO", "reason": None, "exit": rc, "traceback": b"Traceback" in err}
    else:
        p = cli(ws, "bogus", preexec=lambda: os.close(2))
    return {"outcome": "IO", "reason": None, "exit": p.returncode, "traceback": b"Traceback" in (p.stderr or b"")}


def _json_case_bytes(variant):
    obj = harness.case_obj(Builtins.load())
    good = canonical(obj)
    return {"duplicate_key": good.replace(b'{"as_of"', b'{"as_of":"2026-05-15","as_of"', 1),
            "float": good.replace(b'"schema_version":1', b'"schema_version":1.0'),
            "nan": good.replace(b'"schema_version":1', b'"schema_version":NaN'),
            "bool_as_integer": good.replace(b'"schema_version":1', b'"schema_version":true'),
            "trailing_bytes": good + b"x", "leading_whitespace": b" " + good, "bom": b"\xef\xbb\xbf" + good,
            "deep_nesting_100000": b"[" * 100000 + b"]" * 100000,
            "deep_nesting_30000": b"[" * 30000 + b"]" * 30000}[variant]


def h_json_variant(row, ws):
    harness.write_case(ws, "a", raw=_json_case_bytes(row["setup"]["json_variant"]))
    return measure(row, ws, harness.run(ws, "a"))


def h_gate(row, ws):
    sys.path.insert(0, os.path.join(REPO, "tests"))
    import credential_gate
    return credential_gate.oracle_measure()


def h_default_or(row, ws):
    s = row["setup"]
    if "bound" in s:
        import bounds
        return bounds.measure(row, ws)
    for key, fn in (("corpus_mutation", h_corpus_mutation), ("case_mutation", h_case_mutation), ("inject", h_inject),
                    ("sequence", h_sequence), ("export_writer", h_export_writer), ("export_mutation", h_export_mutation),
                    ("guarded_event", h_guard), ("export_of", h_export_of), ("stdio", h_stdio), ("json_variant", h_json_variant),
                    ("gate", h_gate), ("store_tamper", store_tamper_measure), ("checkpoint", h_checkpoint),
                    ("manifest_tamper", h_manifest_tamper), ("export_writer_explicit", h_export_writer_explicit),
                    ("report_tamper", h_report_tamper), ("reuse_check", h_reuse_check)):
        if key in s:
            return fn(row, ws)
    if s.get("cli") in ("decide", "unknown_flag", "missing_arg"):
        return h_cli_usage(row, ws)
    if s.get("cli") == "prepare_inspect_export_tamper":
        return h_cli_flow(row, ws)
    return h_default(row, ws)


def run_case(row):
    ws = harness.workspace()
    try:
        return h_default_or(row, ws)
    finally:
        harness.remove(ws)


def store_tamper_measure(row, ws):
    m = row["setup"]["store_tamper"]
    harness.write_case(ws, "a")
    r = harness.run(ws, "a")
    ident = r["identity"]
    files = package_files(ws, ident)
    unlock_db(ws)
    with db(ws) as conn:
        if m == "report_byte":
            conn.execute("UPDATE package_files SET data=? WHERE identity=? AND name='report.txt'",
                         (b"X" + files["report.txt"][1:], ident))
        elif m == "extra_stored_file":
            conn.execute("INSERT INTO package_files VALUES(?,?,?,?,?)", (ident, "extra.txt", 2, sha256(b"x\n"), b"x\n"))
        else:
            man = json.loads(files["manifest.json"])
            if m == "manifest_self_list":
                man["artifacts"].append({"name": "manifest.json", "length": 0, "sha256": "0" * 64})
            else:
                man["case_id"] = "case-other"
            data = canonical(man)
            conn.execute("UPDATE package_files SET data=?, length=?, sha256=? WHERE identity=? AND name='manifest.json'",
                         (data, len(data), sha256(data), ident))
            conn.execute("UPDATE packages SET manifest_digest=? WHERE identity=?", (sha256(data), ident))
    ins = pipeline.inspect(ws, ident)
    ex = exporter.export(ws, ident, "out")
    return {"outcome": ins["outcome"], "reason": ins["reason"], "exit": EXIT[ins["outcome"]],
            "exportable": ex["outcome"] == "EXPORTED"}


# -- review findings F-01 and F-02 (v0.1.1) ----------------------------------------------------------
def attempt_states(ws):
    with db(ws) as conn:
        return [r[0] for r in conn.execute("SELECT state FROM attempts ORDER BY seq")]


def store_rows(ws):
    """Contents of every data table, for the no-mutation checks (the schema itself is recreated on open)."""
    with db(ws) as conn:
        return {t: conn.execute("SELECT * FROM %s ORDER BY 1, 2" % t).fetchall()
                for t in ("runs", "attempts", "outcomes", "packages", "package_files")}


def h_checkpoint(row, ws):
    """Durable checkpoint states around adapter failures, made by an injected stop or written as a legacy state."""
    kind = row["setup"]["checkpoint"]
    harness.write_case(ws, "a", scenario=row["setup"]["scenario"])
    act = {}
    if kind.startswith("interrupt_tx"):
        original = store.tx

        def failed_without_outcome(conn):
            states = [r[0] for r in conn.execute("SELECT state FROM attempts")]
            done = conn.execute("SELECT count(*) FROM outcomes").fetchone()[0]
            return not done and ("CONTRACT" in states or "GUARD" in states
                                 or states.count("TRANSIENT") + states.count("CONSUMED") >= 2)

        def stop(conn, fn):
            last = conn.execute("SELECT state FROM attempts ORDER BY seq DESC LIMIT 1").fetchone()
            if kind == "interrupt_tx_after_durable_transient" and last == ("TRANSIENT",):
                raise pipeline.Crash()
            if kind == "interrupt_tx_after_committed_failure" and failed_without_outcome(conn):
                raise pipeline.Crash()
            return original(conn, fn)
        store.tx = stop
        interrupted, res = False, None
        try:
            res = harness.run(ws, "a")
        except pipeline.Crash:
            interrupted = True
        finally:
            store.tx = original
        if kind == "interrupt_tx_after_durable_transient":
            with db(ws) as conn:
                act["checkpoint_retry_used"] = conn.execute("SELECT retry_used FROM runs").fetchone()[0]
            act["checkpoint_attempts"] = attempt_states(ws)
            res = harness.run(ws, "a", resume=True)
            act["resume_invocation_calls"] = res.get("invocation_calls")
        else:
            act["interrupted"] = interrupted
            if interrupted:
                res = harness.run(ws, "a", resume=True)
            with db(ws) as conn:
                act["terminal_record"] = conn.execute("SELECT count(*) FROM outcomes").fetchone()[0] > 0
    else:
        try:
            harness.run(ws, "a", abort_after_reserve=1)
        except pipeline.Crash:
            pass
        with db(ws) as conn:
            if kind == "legacy_transient_retry_flag_0":
                conn.execute("UPDATE attempts SET state='TRANSIENT' WHERE seq=1")
            elif kind == "legacy_contract_no_terminal":
                conn.execute("UPDATE attempts SET state='CONTRACT' WHERE seq=1")
            elif kind == "legacy_guard_no_terminal":
                conn.execute("UPDATE attempts SET state='GUARD' WHERE seq=1")
            elif kind == "legacy_exhausted_no_terminal":
                ident = conn.execute("SELECT identity FROM runs").fetchone()[0]
                conn.execute("UPDATE attempts SET state='TRANSIENT' WHERE seq=1")
                conn.execute("INSERT INTO attempts(identity, seq, step, state) VALUES(?, 2, 'DRAFT', 'TRANSIENT')", (ident,))
                conn.execute("UPDATE runs SET retry_used=1")
            else:
                raise AssertionError(kind)
        plain = harness.run(ws, "a")
        act["plain"] = [plain["outcome"], plain["reason"], EXIT[plain["outcome"]]]
        res = harness.run(ws, "a", resume=True)
        act["resume_invocation_calls"] = res.get("invocation_calls")
    out = measure(row, ws, res)
    out.update(act)
    out["attempts"] = attempt_states(ws)
    return out


BIG = 2 * 1024 * 1024 + 1


def h_manifest_tamper(row, ws):
    """A stored package whose manifest (or a bound) is wrong while every local length and hash is kept consistent."""
    t = row["setup"]["manifest_tamper"]
    harness.write_case(ws, "a")
    r = harness.run(ws, "a")
    ident = r["identity"]
    files = package_files(ws, ident)
    man = json.loads(files["manifest.json"])
    unlock_db(ws)

    def put(conn, name, data):
        conn.execute("UPDATE package_files SET data=?, length=?, sha256=? WHERE identity=? AND name=?",
                     (data, len(data), sha256(data), ident, name))
        for a in man["artifacts"]:
            if a["name"] == name:
                a["length"], a["sha256"] = len(data), sha256(data)
    with db(ws) as conn:
        if t == "qa_combined":
            man["schema_version"], man["versions"]["policy"], man["extra_field"] = 999, "unrecognized-policy", "synthetic"
        elif t == "schema_version_999":
            man["schema_version"] = 999
        elif t == "schema_version_string":
            man["schema_version"] = "1"
        elif t == "extra_field":
            man["extra_field"] = "synthetic"
        elif t == "missing_coverage":
            del man["coverage"]
        elif t == "policy_unknown":
            man["versions"]["policy"] = "unrecognized-policy"
        elif t == "policy_known_other_pin":
            man["versions"]["policy"] = "p1-a4"
        elif t == "digest_templates_changed":
            man["digests"]["templates"] = "0" * 64
        elif t == "renderer_r2":
            man["versions"]["renderer"] = "r2"
        elif t == "sources_sha_changed":
            man["sources"][0]["sha256"] = "0" * 64
        elif t == "brief_hash_changed":
            man["brief_hash"] = "1" * 64
        elif t == "as_of_changed":
            man["as_of"] = "2026-05-16"
        elif t == "addendum_state_required":
            man["addendum_state"] = "REQUIRED"
        elif t == "claim_basis_changed":
            man["claim_basis"] = "conformity to a reviewed catalog"
        elif t == "coverage_changed":
            man["coverage"]["REPORT"]["f-h01"] = ["r-title"]
        elif t == "ir_hash_type":
            man["ir_hash"] = 5
        elif t == "drop_report_txt":
            conn.execute("DELETE FROM package_files WHERE identity=? AND name='report.txt'", (ident,))
            man["artifacts"] = [a for a in man["artifacts"] if a["name"] != "report.txt"]
        elif t == "blob_over_limit":
            put(conn, "report.txt", b"A" * BIG)
        elif t == "blob_text_type":
            conn.execute("UPDATE package_files SET data=? WHERE identity=? AND name='report.txt'",
                         (files["report.txt"].decode("ascii"), ident))
        elif t == "row_count_65":
            for i in range(65):
                name, data = "x%03d.bin" % i, b"x"
                conn.execute("INSERT INTO package_files VALUES(?,?,?,?,?)", (ident, name, 1, sha256(data), data))
                man["artifacts"].append({"name": name, "length": 1, "sha256": sha256(data)})
            man["artifacts"].sort(key=lambda a: a["name"])
        elif t == "outcome_blob_over_limit":
            row_o = conn.execute("SELECT case_id,status,reason,counters,report,ir FROM outcomes WHERE identity=?",
                                 (ident,)).fetchone()
            text = b"A" * BIG
            digest = store.record_digest(ident, row_o[0], row_o[1], row_o[2], row_o[3], bytes(row_o[4]), text, bytes(row_o[5]))
            conn.execute("UPDATE outcomes SET text=?, record_digest=? WHERE identity=?", (text, digest, ident))
        else:
            raise AssertionError(t)
        data = canonical(man)
        conn.execute("UPDATE package_files SET data=?, length=?, sha256=? WHERE identity=? AND name='manifest.json'",
                     (data, len(data), sha256(data), ident))
        conn.execute("UPDATE packages SET manifest_digest=? WHERE identity=?", (sha256(data), ident))
    before = store_rows(ws)
    ins = pipeline.inspect(ws, ident)
    ex = exporter.export(ws, ident, "out")
    reuse = harness.run(ws, "a")
    exports = os.path.join(ws, "exports")
    return {"outcome": ins["outcome"], "reason": ins["reason"], "exit": EXIT[ins["outcome"]],
            "exportable": ex["outcome"] == "EXPORTED",
            "reuse": [reuse["outcome"], reuse["reason"], reuse.get("invocation_calls", 0)],
            "export_dir_entries": sorted(os.listdir(exports)) if os.path.isdir(exports) else [],
            "store_rows_unchanged": store_rows(ws) == before}


def h_export_writer_explicit(row, ws):
    """Export with a writer that makes short progress: the command result and the stored package are measured apart."""
    harness.write_case(ws, "a")
    r = harness.run(ws, "a")
    ident = r["identity"]
    before = store_rows(ws)
    hooks = pipeline.Hooks(export_writer=lambda fd, v: os.write(fd, v[:3]))
    ex = exporter.export(ws, ident, "out", hooks=hooks)
    exports = os.path.join(ws, "exports")
    target = os.path.join(exports, "out")
    names = sorted(os.listdir(target)) if os.path.isdir(target) else []
    stored = package_files(ws, ident)
    ins = pipeline.inspect(ws, ident)
    return {"outcome": ex["outcome"], "reason": ex["reason"], "exit": EXIT[ex["outcome"]], "files": names,
            "bytes_equal_store": bool(names) and all(read_bytes(os.path.join(target, n)) == stored[n] for n in names),
            "temp_left": any(n.startswith(".export-") for n in os.listdir(exports)),
            "package_outcome": ins["outcome"],
            "package_unchanged": store_rows(ws) == before and ins.get("manifest_digest") == r["manifest_digest"]}


# -- review finding F-03 (v0.1.2) ---------------------------------------------------------------------
def _first(blocks, status):
    return next(b for b in blocks if b["status"] == status)


def h_report_tamper(row, ws):
    """A stored report, draft or outcome field changed, with every local length, hash and record digest kept consistent."""
    t = row["setup"]["report_tamper"]
    harness.write_case(ws, "a")
    r = harness.run(ws, "a")
    ident = r["identity"]
    files = package_files(ws, ident)
    man = json.loads(files["manifest.json"])
    unlock_db(ws)
    with db(ws) as conn:
        case_id, status, reason, ctr, report, text, ir = conn.execute(
            "SELECT case_id,status,reason,counters,report,text,ir FROM outcomes WHERE identity=?", (ident,)).fetchone()
        rep, draft, ctr = json.loads(bytes(report)), json.loads(bytes(ir)), json.loads(ctr)
        blocks = rep["documents"][0]["blocks"]
        if t == "qa_f03":
            b = _first(blocks, "SUPPORTED")
            b["status"], b["unexpected_field"] = "INVALID_STATUS", "synthetic"
        elif t == "block_status_contradicted":
            _first(blocks, "SUPPORTED")["status"] = "CONTRADICTED"
        elif t == "block_status_unknown_enum":
            _first(blocks, "SUPPORTED")["status"] = "VERIFIED_ELSEWHERE"
        elif t == "block_extra_field":
            _first(blocks, "SUPPORTED")["note"] = "synthetic"
        elif t == "block_missing_reasons":
            del _first(blocks, "SUPPORTED")["reasons"]
        elif t == "block_reasons_changed":
            _first(blocks, "SUPPORTED")["reasons"] = ["MATCH", "REF_REQUIRED"]
        elif t == "block_type_changed":
            _first(blocks, "SUPPORTED")["type"] = "LOCKED"
        elif t == "block_id_changed":
            _first(blocks, "NONFACTUAL_TEMPLATE")["block_id"] = "r-zz"
        elif t == "block_removed":
            blocks.remove(_first(blocks, "NONFACTUAL_TEMPLATE"))
        elif t == "counts_changed":
            rep["documents"][0]["counts"]["supported"] += 1
        elif t == "counts_extra_key":
            rep["documents"][0]["counts"]["other"] = 0
        elif t == "document_extra_key":
            rep["documents"][0]["note"] = "synthetic"
        elif t == "coverage_report_and_manifest_changed":
            fid = sorted(rep["documents"][0]["coverage"])[0]
            rep["documents"][0]["coverage"][fid] = ["r-title"]
            man["coverage"]["REPORT"][fid] = ["r-title"]
        elif t == "repair_used_flipped":
            rep["repair_used"] = not rep["repair_used"]
        elif t == "review_blocked_ids_nonempty":
            rep["review"]["blocked_block_ids"] = [blocks[0]["block_id"]]
        elif t == "schema_version_true":
            rep["schema_version"] = True
        elif t == "counters_report_and_outcome_changed":
            ctr["attempted"] += 1
            rep["counters"] = ctr
        elif t == "outcome_counters_type":
            ctr["completed"] = str(ctr["completed"])
            rep["counters"] = ctr
        elif t == "ir_extra_top_key":
            draft["note"] = "synthetic"
        elif t == "ir_block_extra_field":
            next(b for s in draft["documents"][0]["sections"] for b in s["blocks"] if b["type"] == "FACT")["note"] = "synthetic"
        elif t == "ir_plan_digest_changed":
            draft["plan_digest"] = "0" * 64
        elif t == "ir_block_text_changed":
            b = next(b for s in draft["documents"][0]["sections"] for b in s["blocks"] if b["type"] == "TEMPLATE")
            b["text"] = b["text"] + " "
        else:
            raise AssertionError(t)
        report_new, ir_new, ctr_new = canonical(rep), canonical(draft), canonical(ctr).decode("ascii")
        digest = store.record_digest(ident, case_id, status, reason, ctr_new, report_new, bytes(text), ir_new)
        conn.execute("UPDATE outcomes SET report=?, ir=?, counters=?, record_digest=? WHERE identity=?",
                     (report_new, ir_new, ctr_new, digest, ident))
        man["ir_hash"] = sha256(ir_new)
        conn.execute("UPDATE package_files SET data=?, length=?, sha256=? WHERE identity=? AND name='report.json'",
                     (report_new, len(report_new), sha256(report_new), ident))
        for a in man["artifacts"]:
            if a["name"] == "report.json":
                a["length"], a["sha256"] = len(report_new), sha256(report_new)
        data = canonical(man)
        conn.execute("UPDATE package_files SET data=?, length=?, sha256=? WHERE identity=? AND name='manifest.json'",
                     (data, len(data), sha256(data), ident))
        conn.execute("UPDATE packages SET manifest_digest=? WHERE identity=?", (sha256(data), ident))
    before = store_rows(ws)
    ins = pipeline.inspect(ws, ident)
    ex = exporter.export(ws, ident, "out")
    reuse = harness.run(ws, "a")
    exports = os.path.join(ws, "exports")
    return {"outcome": ins["outcome"], "reason": ins["reason"], "exit": EXIT[ins["outcome"]],
            "exportable": ex["outcome"] == "EXPORTED",
            "reuse": [reuse["outcome"], reuse["reason"], reuse.get("invocation_calls", 0)],
            "export_dir_entries": sorted(os.listdir(exports)) if os.path.isdir(exports) else [],
            "store_rows_unchanged": store_rows(ws) == before}


def h_reuse_check(row, ws):
    """A valid package that used a repair or an addendum still passes the full check on reuse and inspect."""
    st = row["setup"]
    harness.write_case(ws, "a", **{k: v for k, v in st.items() if k in ("scenario", "addendum_state", "addendum_required")})
    r = harness.run(ws, "a")
    with db(ws) as conn:
        rep = json.loads(bytes(conn.execute("SELECT report FROM outcomes").fetchone()[0]))
    reuse = harness.run(ws, "a")
    ins = pipeline.inspect(ws, r["identity"])
    return {"outcome": r["outcome"], "reason": r["reason"], "exit": EXIT[r["outcome"]], "repair_used": rep["repair_used"],
            "reuse": [reuse["outcome"], reuse["reason"], reuse.get("invocation_calls", 0)],
            "inspect_exportable": ins.get("exportable", False)}
