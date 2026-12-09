"""Pinned built-in data (corpus, policy, grammar, templates, scenarios) and corpus validation."""
import copy
import os

from . import registry
from .common import (DOC_KINDS, HEX64_RE, exact_keys, is_id, is_int, obj_hash, parse_date,
                     parse_month, rejected, sha256)
from .grammar import Grammar
from .strictjson import JSONRejected, loads

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
MAX_SOURCES = 16
MAX_FACTS = 128
SOURCE_LIMIT = 64 * 1024
FILE_FOR = {"grammar": "grammar-%s.json", "templates": "templates-%s.json", "policy": "policy-%s.json",
            "scenarios": "scenarios-%s.json"}
FACT_KEYS = ("fact_id", "subject", "action", "relation", "quantity", "unit", "period", "scope", "polarity",
             "maturity", "approval", "valid_from", "valid_until", "allowed_document_types")
PROP_KEYS = ("subject", "action", "relation", "quantity", "unit", "period", "scope", "polarity")


def _read(rel):
    with open(os.path.join(DATA, rel), "rb") as fh:
        return fh.read(4 * 1024 * 1024 + 1)


class Builtins:
    """Trusted installed data. Tests may build a modified copy through the internal API only."""

    def __init__(self, corpus_pins, file_pins, corpus_bytes, file_bytes):
        self.corpus_pins = corpus_pins
        self.file_pins = file_pins
        self.corpus_bytes = corpus_bytes
        self.file_bytes = file_bytes

    @classmethod
    def load(cls):
        corpus_bytes = {}
        for ver, metas in registry.CORPUS.items():
            for meta in metas:
                corpus_bytes[(ver, meta["source_id"])] = _read("corpus/%s/%s" % (ver, meta["basename"]))
        file_bytes = {}
        for key in registry.FILES:
            kind, ver = key.split("/")
            file_bytes[key] = _read(FILE_FOR[kind] % ver)
        return cls(copy.deepcopy(registry.CORPUS), dict(registry.FILES), corpus_bytes, file_bytes)

    def with_corpus(self, version, sources):
        """Internal test API: a copy whose corpus version holds the given {source_id: (basename, bytes)}."""
        new = Builtins(copy.deepcopy(self.corpus_pins), dict(self.file_pins), dict(self.corpus_bytes), dict(self.file_bytes))
        metas = []
        for sid, (basename, data, as_of) in sorted(sources.items()):
            metas.append({"source_id": sid, "basename": basename, "sha256": sha256(data), "as_of": as_of,
                          "fact_schema_version": 1})
            new.corpus_bytes[(version, sid)] = data
        new.corpus_pins[version] = metas
        return new

    def pinned(self, kind, version):
        """Return (object, digest) for a pinned data file after recomputing its digest."""
        key = "%s/%s" % (kind, version)
        if key not in self.file_pins:
            raise rejected("UNKNOWN_SCENARIO" if kind == "scenarios" else "UNKNOWN_VERSION")
        data = self.file_bytes[key]
        if sha256(data) != self.file_pins[key]:
            raise rejected("UNKNOWN_VERSION")
        try:
            return loads(data, 4 * 1024 * 1024), self.file_pins[key]
        except JSONRejected:
            raise rejected("UNKNOWN_VERSION") from None

    def corpus(self, version):
        if version not in self.corpus_pins:
            raise rejected("UNKNOWN_VERSION")
        metas = self.corpus_pins[version]
        for meta in metas:
            if sha256(self.corpus_bytes[(version, meta["source_id"])]) != meta["sha256"]:
                raise rejected("UNKNOWN_VERSION")
        return metas, obj_hash(metas)


def fact_key(f):
    return (f["subject"], f["action"], f["relation"], f["unit"], f["period"], f["scope"])


def proposition_of(f):
    return {k: f[k] for k in PROP_KEYS}


def validate_corpus(metas, raw, grammar, as_of):
    """Validate exact corpus bytes; return {(source_id, fact_id): fact}. Raises REJECTED codes."""
    if len(metas) > MAX_SOURCES:
        raise rejected("INPUT_LIMIT")
    sources = []
    for meta in metas:
        try:
            src = loads(raw[meta["source_id"]], SOURCE_LIMIT)
        except JSONRejected as exc:
            raise rejected("INPUT_LIMIT" if exc.code == "INPUT_LIMIT" else "CORPUS_SCHEMA") from None
        if (not exact_keys(src, ("schema_version", "source_id", "as_of", "facts")) or src["schema_version"] != 1
                or not is_int(src["schema_version"]) or src["source_id"] != meta["source_id"]
                or src["as_of"] != meta["as_of"] or type(src["facts"]) is not list):
            raise rejected("CORPUS_SCHEMA")
        sources.append(src)
    total = sum(len(s["facts"]) for s in sources)
    if total > MAX_FACTS:
        raise rejected("INPUT_LIMIT")
    facts = {}
    for src in sources:
        for f in src["facts"]:
            _check_fact_schema(f, grammar)
    ids = set()
    for src in sources:
        for f in src["facts"]:
            if f["fact_id"] in ids:
                raise rejected("CORPUS_SCHEMA")
            ids.add(f["fact_id"])
            facts[(src["source_id"], f["fact_id"])] = f
    keys = set()
    for f in facts.values():
        k = fact_key(f)
        if k in keys:
            raise rejected("CORPUS_DUPLICATE_KEY")
        keys.add(k)
    as_of_month = (as_of.year, as_of.month)
    for src in sources:
        if parse_date(src["as_of"]) is None:
            raise rejected("CORPUS_DATE")
        if parse_date(src["as_of"]) > as_of:
            raise rejected("CORPUS_DATE")
    for f in facts.values():
        vf, vu, per = parse_date(f["valid_from"]), parse_date(f["valid_until"]), parse_month(f["period"])
        if vf is None or vu is None or per is None or not vf < vu or per > as_of_month:
            raise rejected("CORPUS_DATE")
    return facts


def _check_fact_schema(f, grammar):
    ok = (exact_keys(f, FACT_KEYS) and is_id(f["fact_id"]) and f["relation"] == "EQ"
          and f["maturity"] == "SYNTHETIC" and f["approval"] in ("APPROVED", "WITHHELD", "RETIRED")
          and f["subject"] in grammar.subjects and f["action"] in grammar.actions
          and f["unit"] in grammar.units and f["scope"] in grammar.scopes
          and f["polarity"] in ("POS", "NEG") and is_int(f["quantity"]) and 0 <= f["quantity"] <= 999999
          and type(f["allowed_document_types"]) is list and f["allowed_document_types"]
          and len(set(f["allowed_document_types"])) == len(f["allowed_document_types"])
          and all(k in DOC_KINDS for k in f["allowed_document_types"]))
    if ok:
        ok = (f["polarity"] == "POS" and f["quantity"] >= 1) or (f["polarity"] == "NEG" and f["quantity"] == 0)
    if ok:
        ok = all(type(f[k]) is str for k in ("valid_from", "valid_until", "period"))
        ok = ok and _shape_date(f["valid_from"]) and _shape_date(f["valid_until"]) and _shape_month(f["period"])
    if not ok:
        raise rejected("CORPUS_SCHEMA")


def _shape_date(v):
    return len(v) == 10 and v[4] == "-" and v[7] == "-" and (v[:4] + v[5:7] + v[8:]).isdigit()


def _shape_month(v):
    return len(v) == 7 and v[4] == "-" and (v[:4] + v[5:]).isdigit()


def eligibility_codes(fact, kind, as_of):
    codes = []
    if fact["approval"] == "WITHHELD":
        codes.append("REF_INELIGIBLE_WITHHELD")
    if fact["approval"] == "RETIRED":
        codes.append("REF_INELIGIBLE_RETIRED")
    if not parse_date(fact["valid_from"]) <= as_of < parse_date(fact["valid_until"]):
        codes.append("REF_INELIGIBLE_DATE")
    if kind not in fact["allowed_document_types"]:
        codes.append("REF_INELIGIBLE_KIND")
    return codes


def load_grammar(builtins, version="g1"):
    spec, digest = builtins.pinned("grammar", version)
    return Grammar(spec), digest


def is_hex64(v):
    return type(v) is str and HEX64_RE.fullmatch(v) is not None
