"""Shared helpers: outcomes, canonical JSON, hashing and strict field checks."""
import datetime
import hashlib
import json
import re

ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
BASENAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
HEX64_RE = re.compile(r"[0-9a-f]{64}")
DATE_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
MONTH_RE = re.compile(r"([0-9]{4})-([0-9]{2})")
YEAR_MIN, YEAR_MAX = 2000, 2099
DOC_KINDS = ("REPORT", "ADDENDUM")


class Fail(Exception):
    """A closed, reportable outcome. terminal=False marks an invocation-only HOLD."""

    def __init__(self, outcome, reason, terminal=True):
        super().__init__(reason)
        self.outcome = outcome
        self.reason = reason
        self.terminal = terminal


def rejected(reason):
    return Fail("REJECTED", reason)


def error(reason):
    return Fail("ERROR", reason)


def canonical(obj):
    """Canonical JSON bytes: ASCII-escaped, sorted keys, compact separators, one LF."""
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def obj_hash(obj):
    return sha256(canonical(obj))


def printable(text, allow_lf=False):
    for ch in text:
        o = ord(ch)
        if not (0x20 <= o <= 0x7E or (allow_lf and o == 0x0A)):
            return False
    return True


def is_id(value):
    return type(value) is str and ID_RE.fullmatch(value) is not None


def is_int(value):
    return type(value) is int


def parse_date(value):
    """Strict Gregorian YYYY-MM-DD inside the closed year domain, or None."""
    if type(value) is not str:
        return None
    m = DATE_RE.fullmatch(value)
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    if not YEAR_MIN <= y <= YEAR_MAX:
        return None
    try:
        return datetime.date(y, mo, d)
    except ValueError:
        return None


def parse_month(value):
    """Strict YYYY-MM inside the closed year domain, as (year, month), or None."""
    if type(value) is not str:
        return None
    m = MONTH_RE.fullmatch(value)
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    if not (YEAR_MIN <= y <= YEAR_MAX and 1 <= mo <= 12):
        return None
    return (y, mo)


def exact_keys(obj, keys):
    return type(obj) is dict and set(obj) == set(keys)
