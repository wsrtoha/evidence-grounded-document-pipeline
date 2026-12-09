"""Structural tests: grammar uniqueness and round trip, transitions, pinned data, module boundaries."""
import ast
import hashlib
import itertools
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

from evidence_pipeline import registry, strictjson, transitions  # noqa: E402
from evidence_pipeline.catalog import Builtins, load_grammar  # noqa: E402
from evidence_pipeline.grammar import FORMS, MONTHS, Grammar, GrammarError  # noqa: E402

PKG = os.path.join(REPO, "evidence_pipeline")


def grammar():
    return load_grammar(Builtins.load())[0]


def tuples(g):
    return itertools.product(sorted(g.subjects), sorted(g.actions), sorted(g.units), sorted(g.scopes))


def prop(s, a, u, sc, q=12, period="2026-03", pol="POS"):
    return {"subject": s, "action": a, "relation": "EQ", "quantity": q, "unit": u, "period": period, "scope": sc,
            "polarity": pol}


class GrammarTests(unittest.TestCase):
    def test_dictionary_product_unique_and_round_trip(self):
        """Every dictionary tuple in every form and number category parses back to itself, exactly once."""
        g = grammar()
        seen = set()
        n = 0
        for s, a, u, sc in tuples(g):
            for form in FORMS:
                pol = "NEG" if form.startswith("N") else "POS"
                for q in ((0,) if pol == "NEG" else (1, 2, 999999)):
                    p = prop(s, a, u, sc, q, pol=pol)
                    text = g.format(p, form)
                    self.assertNotIn(text, seen)
                    seen.add(text)
                    readings = g.parse_all(text)
                    self.assertEqual(readings, [(form, p)])
                    n += 1
        self.assertEqual(n, 3 * 2 * 3 * 3 * (2 * 3 + 2))

    def test_full_numeric_domain_round_trip(self):
        g = grammar()
        for q in range(1, 1000000):
            p = prop("north-branch", "catalogued", "seed-packet", "seed-vault", q)
            self.assertEqual(g.parse(g.format(p, "P1")), p)

    def test_all_months_in_domain_round_trip(self):
        g = grammar()
        count = 0
        for year in range(2000, 2100):
            for month in range(1, 13):
                for form in FORMS:
                    pol = "NEG" if form.startswith("N") else "POS"
                    p = prop("mobile-cart", "labeled", "donor-card", "garden-shed", 0 if pol == "NEG" else 3,
                             "%04d-%02d" % (year, month), pol)
                    self.assertEqual(g.parse(g.format(p, form)), p)
                    count += 1
        self.assertEqual(count, 1200 * 4)

    def test_years_outside_domain_and_malformed_numbers_do_not_parse(self):
        g = grammar()
        for text in ("The north branch catalogued 12 seed packets during March 1999 in the seed vault.",
                     "The north branch catalogued 12 seed packets during March 2100 in the seed vault.",
                     "The north branch catalogued 12 seed packets during march 2026 in the seed vault.",
                     "The north branch catalogued 12 seed packets during March 2026 in the seed vault",
                     "the north branch catalogued 12 seed packets during March 2026 in the seed vault.",
                     "The north branch catalogued  12 seed packets during March 2026 in the seed vault.",
                     "The north branch catalogued no seed packet during March 2026 in the seed vault.",
                     "During March 2026, The north branch catalogued 12 seed packets in the seed vault."):
            self.assertIsNone(g.parse(text), text)

    def test_canonical_and_equivalent_forms_name_the_same_proposition(self):
        g = grammar()
        for s, a, u, sc in tuples(g):
            p = prop(s, a, u, sc, 7)
            self.assertEqual(g.parse(g.format(p, "P1")), g.parse(g.format(p, "P2")))

    def test_dictionary_rules_reject_reserved_words_and_duplicates(self):
        base = json.loads(Builtins.load().file_bytes["grammar/g1"])
        for mutate in (lambda d: d["subjects"].update({"x": "the north during"}),
                       lambda d: d["scopes"].update({"y": "the seed vault"}),
                       lambda d: d["units"].update({"z": ["Seed bag", "seed bags"]}),
                       lambda d: d["subjects"].update({"w": "the march branch"})):
            d = json.loads(json.dumps(base))
            mutate(d)
            with self.assertRaises(GrammarError):
                Grammar(d)

    def test_months_list(self):
        self.assertEqual(len(MONTHS), 12)


class StrictJSONTests(unittest.TestCase):
    def test_depth_limit(self):
        self.assertEqual(strictjson.loads(b"[" * 16 + b"]" * 16, 1024), [[[[[[[[[[[[[[[[]]]]]]]]]]]]]]]])
        with self.assertRaises(strictjson.JSONRejected) as cm:
            strictjson.loads(b"[" * 17 + b"]" * 17, 1024)
        self.assertEqual(cm.exception.code, "INPUT_DEPTH")

    def test_depth_scan_ignores_brackets_in_strings(self):
        self.assertEqual(strictjson.loads(b'{"a":"[[[[[[[[[[[[[[[[[[[["}', 1024), {"a": "[" * 20})

    def test_rejections(self):
        for data, code in ((b'{"a":1,"a":2}', "INPUT_SCHEMA"), (b'{"a":1.5}', "INPUT_SCHEMA"), (b'{"a":NaN}', "INPUT_SCHEMA"),
                           (b'{"a":Infinity}', "INPUT_SCHEMA"), (b'{"a":12345678}', "INPUT_LIMIT"), (b'{"a":1}\n\n', "INPUT_SCHEMA"),
                           (b' {"a":1}', "INPUT_SCHEMA"), (b'\xef\xbb\xbf{"a":1}', "INPUT_SCHEMA"), (b'{"a":"\xff"}', "INPUT_SCHEMA"),
                           (b'{"a":1} x', "INPUT_SCHEMA"), (b"x" * 11, "INPUT_LIMIT")):
            with self.assertRaises(strictjson.JSONRejected, msg=data[:20]) as cm:
                strictjson.loads(data, 10 if code == "INPUT_LIMIT" and len(data) > 10 else 1024)
            self.assertEqual(cm.exception.code, code)

    def test_single_terminal_lf_allowed(self):
        self.assertEqual(strictjson.loads(b'{"a":-1234567}\n', 64), {"a": -1234567})


class TransitionTests(unittest.TestCase):
    def test_every_unlisted_pair_is_forbidden(self):
        events = {ev for _, ev, _ in transitions.TABLE} | {ev for ev, _ in transitions.ANY_WORKING}
        states = transitions.WORKING + transitions.TERMINAL
        allowed = {(s, ev): d for s, ev, d in transitions.TABLE}
        for s in transitions.WORKING:
            for ev, d in transitions.ANY_WORKING:
                allowed[(s, ev)] = d
        for s in states:
            for ev in events:
                m = transitions.Machine()
                m.state = s
                if (s, ev) in allowed:
                    self.assertEqual(m.go(ev), allowed[(s, ev)])
                else:
                    with self.assertRaises(transitions.TransitionError):
                        m.go(ev)

    def test_terminal_states_have_no_exit(self):
        for s in transitions.TERMINAL:
            self.assertFalse([1 for src, _, _ in transitions.TABLE if src == s])
        self.assertNotIn("LOCAL_ACCEPTED", transitions.WORKING + transitions.TERMINAL)

    def test_readme_diagram_is_generated_from_the_table(self):
        with open(os.path.join(REPO, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        with open(os.path.join(REPO, "architecture", "states.mmd"), encoding="utf-8") as fh:
            mmd = fh.read()
        self.assertEqual(mmd, transitions.mermaid())
        self.assertIn("```mermaid\n" + mmd + "```", readme)


class PinnedDataTests(unittest.TestCase):
    def test_registry_matches_data_files(self):
        data = os.path.join(PKG, "data")
        for key, digest in registry.FILES.items():
            kind, ver = key.split("/")
            name = {"grammar": "grammar-%s.json", "templates": "templates-%s.json", "policy": "policy-%s.json",
                    "scenarios": "scenarios-%s.json"}[kind] % ver
            with open(os.path.join(data, name), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), digest)
        for ver, metas in registry.CORPUS.items():
            for m in metas:
                with open(os.path.join(data, "corpus", ver, m["basename"]), "rb") as fh:
                    self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), m["sha256"])

    def test_changed_pin_is_rejected(self):
        b = Builtins.load()
        b.file_bytes["policy/p1"] = b.file_bytes["policy/p1"].replace(b'"allowance":8', b'"allowance":9')
        with self.assertRaises(Exception) as cm:
            b.pinned("policy", "p1")
        self.assertEqual(getattr(cm.exception, "reason", None), "UNKNOWN_VERSION")

    def test_data_files_are_canonical_ascii(self):
        for d, _, files in os.walk(os.path.join(PKG, "data")):
            for f in files:
                with open(os.path.join(d, f), "rb") as fh:
                    raw = fh.read()
                obj = json.loads(raw)
                self.assertEqual(raw, (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode())


class BoundaryTests(unittest.TestCase):
    def _imports(self, path):
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        out = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                out |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                out.add((node.module or "").split(".")[0] if node.level == 0 else "." + (node.module or ""))
        return out

    def test_runtime_never_imports_network_process_or_dynamic_code(self):
        banned = {"socket", "subprocess", "urllib", "http", "ssl", "ftplib", "smtplib", "importlib", "ctypes",
                  "multiprocessing", "asyncio", "pickle", "shelve"}
        for f in sorted(os.listdir(PKG)):
            if f.endswith(".py"):
                self.assertFalse(self._imports(os.path.join(PKG, f)) & banned, f)
                with open(os.path.join(PKG, f), encoding="utf-8") as fh:
                    src = fh.read()
                self.assertIsNone(re.search(r"(?<![.\w])(eval|exec|compile|__import__)\(", src), f)

    def test_readback_does_not_import_the_renderer(self):
        imps = self._imports(os.path.join(PKG, "readback.py"))
        self.assertFalse({".render", "render"} & imps)

    def test_cli_has_no_decision_command_or_fault_options(self):
        with open(os.path.join(PKG, "cli.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("decide", src)
        self.assertNotIn("environ", src)
        for f in os.listdir(PKG):
            if f.endswith(".py"):
                with open(os.path.join(PKG, f), encoding="utf-8") as fh:
                    self.assertNotIn("os.environ", fh.read(), f)


if __name__ == "__main__":
    unittest.main()
