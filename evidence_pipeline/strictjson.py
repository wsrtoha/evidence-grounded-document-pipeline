"""Strict JSON loading: bounded bytes, a depth prescan, duplicate-key and number rules."""
import json

MAX_DEPTH = 16
MAX_INT_DIGITS = 7
_WS = b" \t\r\n"


class JSONRejected(Exception):
    """Raised with code INPUT_LIMIT, INPUT_DEPTH or INPUT_SCHEMA."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _no_dup(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise JSONRejected("INPUT_SCHEMA")
        out[k] = v
    return out


def _bad_number(_text):
    raise JSONRejected("INPUT_SCHEMA")


def _int(text):
    digits = text[1:] if text.startswith("-") else text
    if len(digits) > MAX_INT_DIGITS:
        raise JSONRejected("INPUT_LIMIT")
    return int(text)


def _depth_ok(text):
    """String-aware bracket scan; root object or array is depth 1."""
    depth = 0
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                return False
        elif ch in "]}":
            depth -= 1
    return True


def loads(data, limit):
    """Parse one JSON value from bytes; at most one terminal LF; nothing else around it."""
    if type(data) is not bytes:
        raise JSONRejected("INPUT_SCHEMA")
    if len(data) > limit:
        raise JSONRejected("INPUT_LIMIT")
    if data.startswith(b"\xef\xbb\xbf"):
        raise JSONRejected("INPUT_SCHEMA")
    if data.endswith(b"\n"):
        data = data[:-1]
    if not data or data[:1] in _WS or data[-1:] in _WS:
        raise JSONRejected("INPUT_SCHEMA")
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise JSONRejected("INPUT_SCHEMA") from None
    if not _depth_ok(text):
        raise JSONRejected("INPUT_DEPTH")
    try:
        return json.loads(text, object_pairs_hook=_no_dup, parse_float=_bad_number,
                          parse_constant=_bad_number, parse_int=_int)
    except JSONRejected:
        raise
    except (ValueError, RecursionError, MemoryError):
        raise JSONRejected("INPUT_SCHEMA") from None
