"""Scripted author and reviewer adapters driven by the pinned scenario registry.

They simulate untrusted outputs: every response leaves here as bytes and is parsed and checked
by the pipeline exactly as an external response would be.
"""
import json

from .catalog import proposition_of
from .verifier import distinct_block_ids

STEP_ROLE = {"DRAFT": "AUTHOR", "REVIEW": "REVIEWER", "REPAIR": "AUTHOR", "REREVIEW": "REVIEWER"}
STEP_LIST = {"DRAFT": "author", "REVIEW": "review", "REPAIR": "repair", "REREVIEW": "rereview"}


def _dump(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class ScriptedAdapters:
    def __init__(self, lc):
        self.lc = lc
        self.scenario = lc.scenario

    def has_repair(self):
        return bool(self.scenario["repair"])

    def call(self, step, request, index):
        """Return raw envelope bytes for the index-th call of this step."""
        steps = self.scenario[STEP_LIST[step]]
        if index >= len(steps):
            return b""
        spec = steps[index]
        role = STEP_ROLE[step]
        version = self.lc.versions["author" if role == "AUTHOR" else "reviewer"]
        env = {"schema_version": 1, "role": role, "step": step, "identity": request["identity"],
               "case_id": self.lc.case_id, "adapter_version": version, "bound_digest": request["bound_digest"],
               "status": "OK", "payload": None}
        kind = spec["kind"]
        if kind == "RAW":
            return spec["raw"].encode("ascii")
        if kind in ("TIMEOUT", "UNAVAILABLE"):
            env["status"] = kind
            return _dump(env)
        if kind == "PAYLOAD":
            env["payload"] = spec["payload"]
        elif role == "AUTHOR":
            env["payload"] = self._draft(spec["draft"], request)
        else:
            env["payload"], stale = self._review(spec, request["draft"])
            if stale:
                env["bound_digest"] = "0" * 64
        env.update(spec.get("pin_override", {}))
        return _dump(env)

    def _draft(self, spec, request):
        docs = []
        for d in spec["documents"]:
            secs = []
            for s in d["sections"]:
                secs.append({"section_id": s["section_id"], "blocks": [self._block(b) for b in s["blocks"]]})
            docs.append({"kind": d["kind"], "sections": secs})
        return {"schema_version": 1, "case_id": self.lc.case_id, "identity": request["identity"],
                "plan_digest": self.lc.plan_digest, "documents": docs}

    def _fact(self, pair):
        return self.lc.facts.get((pair[0], pair[1]))

    def _block(self, b):
        t = b["t"]
        if t == "T":
            text = b.get("text", self.lc.templates["templates"].get(b["tpl"], ""))
            return {"block_id": b["id"], "type": "TEMPLATE", "template_id": b["tpl"], "text": text}
        g = self.lc.grammar
        if t == "L":
            lock = self.lc.templates["locks"][b["lock"]]
            prop = dict(lock["proposition"])
            text = g.format(prop, b["form"]) if "form" in b else lock["text"]
            return {"block_id": b["id"], "type": "LOCKED", "lock_id": b["lock"], "text": text,
                    "reference": dict(lock["reference"]), "proposition": prop}
        base = self._fact(b.get("like", b["ref"]))
        prop = proposition_of(base)
        prop.update(b.get("say", {}))
        prop.update(b.get("prop", {}))
        form = b.get("form", "P1")
        if prop["polarity"] == "NEG":
            form = {"P1": "N1", "P2": "N2"}.get(form, form)
        text = b["text"] if "text" in b else g.format(prop, form)
        out = {"block_id": b["id"], "type": "FACT", "text": text, "proposition": prop}
        mode = b.get("ref_mode", "object")
        if mode == "object":
            out["reference"] = {"source_id": b["ref"][0], "fact_id": b["ref"][1]}
        elif mode == "null":
            out["reference"] = None
        elif mode == "list":
            out["reference"] = list(b["ref"])
        return out

    def _review(self, spec, draft):
        ids = distinct_block_ids(draft)
        blocked = set(spec.get("block", []))
        mode = spec.get("mode", "normal")
        templates = {b["block_id"] for doc in draft["documents"] for s in doc["sections"] for b in s["blocks"]
                     if b["type"] == "TEMPLATE"}
        decisions = [{"block_id": i, "decision": "BLOCK" if i in blocked else "PASS"} for i in sorted(ids)]
        findings = [{"block_id": i, "reason": "UNSUPPORTED_CLAIM", "severity": "BLOCK", "fact_ids": []}
                    for i in sorted(blocked)]
        verdict = "BLOCK" if blocked else "PASS"
        if mode == "missing_template":
            decisions = [d for d in decisions if d["block_id"] not in templates]
        elif mode == "extra":
            decisions.append({"block_id": "zz-extra", "decision": "PASS"})
        elif mode == "duplicate":
            decisions.insert(0, dict(decisions[0]))
        elif mode == "inconsistent":
            verdict = "BLOCK"
        return {"decisions": decisions, "findings": findings, "verdict": verdict}, mode == "stale"
