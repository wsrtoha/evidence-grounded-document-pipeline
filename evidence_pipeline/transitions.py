"""Normative state transitions. The README diagram is generated from TABLE."""

WORKING = ("RECEIVED", "VALIDATED", "DRAFTED", "CONTENT_CHECKED", "REVIEW_CHECKED", "RENDERED")
TERMINAL = ("PACKAGE_VERIFIED", "PARTIAL", "HOLD", "REJECTED", "ERROR")
TABLE = (
    ("RECEIVED", "valid strict input and pinned corpus", "VALIDATED"),
    ("RECEIVED", "input or corpus invalid", "REJECTED"),
    ("VALIDATED", "author returns a valid draft envelope", "DRAFTED"),
    ("DRAFTED", "deterministic checks complete", "CONTENT_CHECKED"),
    ("CONTENT_CHECKED", "valid reviewer envelope", "REVIEW_CHECKED"),
    ("REVIEW_CHECKED", "blocked, repair unused and available", "DRAFTED"),
    ("REVIEW_CHECKED", "blocked after repair or no repair", "HOLD"),
    ("REVIEW_CHECKED", "all checks pass, render and readback pass", "RENDERED"),
    ("RENDERED", "verified package committed", "PACKAGE_VERIFIED"),
    ("RENDERED", "verified report committed, addendum unknown", "PARTIAL"),
)
ANY_WORKING = (
    ("allowance exhausted", "HOLD"),
    ("adapter contract failure, exhausted retry, render or readback failure", "ERROR"),
)


class TransitionError(Exception):
    pass


class Machine:
    def __init__(self):
        self.state = "RECEIVED"

    def go(self, event):
        for src, ev, dst in TABLE:
            if src == self.state and ev == event:
                self.state = dst
                return dst
        if self.state in WORKING:
            for ev, dst in ANY_WORKING:
                if ev == event:
                    self.state = dst
                    return dst
        raise TransitionError("%s --%s--> forbidden" % (self.state, event))


def mermaid():
    lines = ["stateDiagram-v2", "    [*] --> RECEIVED"]
    for src, ev, dst in TABLE:
        lines.append("    %s --> %s: %s" % (src, dst, ev))
    lines.append("    state \"any working state\" as ANY")
    for ev, dst in ANY_WORKING:
        lines.append("    ANY --> %s: %s" % (dst, ev))
    for t in TERMINAL:
        lines.append("    %s --> [*]" % t)
    return "\n".join(lines) + "\n"
