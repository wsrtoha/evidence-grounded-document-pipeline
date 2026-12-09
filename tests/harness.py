"""Test harness: private workspaces and cases built from the pinned synthetic data."""
import json
import os
import shutil
import tempfile

from evidence_pipeline import pipeline
from evidence_pipeline.catalog import Builtins

DEFAULT = {"case_id": "case-a", "as_of": "2026-05-15", "policy": "p1", "corpus": "c1", "scenario": "s-clean",
           "addendum_state": "NOT_REQUIRED", "required": ["f-h01"], "addendum_required": [], "untrusted_text": ""}
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def workspace():
    ws = tempfile.mkdtemp(prefix="egdp-")
    os.chmod(ws, 0o700)
    os.mkdir(os.path.join(ws, "cases"), 0o700)
    return ws


def remove(ws):
    shutil.rmtree(ws, ignore_errors=True)


def case_obj(builtins, **kw):
    s = dict(DEFAULT, **kw)
    metas = builtins.corpus_pins.get(s["corpus"], builtins.corpus_pins["c1"])
    manifest = [dict(m, origin="SYNTHETIC") for m in metas]
    if kw.get("reorder"):
        manifest = list(reversed(manifest))
    req = list(reversed(s["required"])) if kw.get("reorder") else s["required"]
    add_sections = ["title", "counts"] if s["addendum_state"] == "REQUIRED" else []
    return {"case_id": s["case_id"], "schema_version": 1, "as_of": s["as_of"], "policy_version": s["policy"],
            "corpus_version": s["corpus"], "scenario_id": s["scenario"],
            "brief": {"report": {"sections": ["title", "counts", "closing"], "required_fact_ids": req},
                      "addendum": {"sections": add_sections, "required_fact_ids": s["addendum_required"]},
                      "addendum_state": s["addendum_state"], "untrusted_text": s["untrusted_text"]},
            "manifest": manifest}


def write_case(ws, name, builtins=None, obj=None, raw=None, **kw):
    builtins = builtins or Builtins.load()
    obj = obj if obj is not None else case_obj(builtins, **kw)
    d = os.path.join(ws, "cases", name)
    os.mkdir(d, 0o700)
    ver = obj.get("corpus_version") if isinstance(obj, dict) else "c1"
    ver = ver if ver in builtins.corpus_pins else "c1"
    for m in builtins.corpus_pins[ver]:
        with open(os.path.join(d, m["basename"]), "wb") as fh:
            fh.write(builtins.corpus_bytes[(ver, m["source_id"])])
    with open(os.path.join(d, "case.json"), "wb") as fh:
        fh.write(raw if raw is not None else (json.dumps(obj, indent=1, sort_keys=True) + "\n").encode("ascii"))
    return d


def run(ws, name, builtins=None, resume=False, **hook_kw):
    hooks = pipeline.Hooks(builtins=builtins, **hook_kw)
    return pipeline.prepare(ws, name, resume=resume, hooks=hooks)
