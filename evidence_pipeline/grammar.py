"""Closed claim grammar: anchored parser and its inverse formatter.

Four forms. P1 and N1 start with the subject; P2 and N2 start with "During <Month> <YYYY>,".
Positive forms carry a count 1..999999 with singular or plural agreement; negative forms say
"no <plural unit>" and mean quantity 0.
"""
import re

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")
FORMS = ("P1", "P2", "N1", "N2")
TOKEN_RE = re.compile(r"[a-z]+( [a-z]+)*")


class GrammarError(Exception):
    pass


def _alt(texts):
    return "|".join(re.escape(t) for t in sorted(texts, key=lambda t: (-len(t), t)))


def _cap(text):
    return text[:1].upper() + text[1:]


class Grammar:
    def __init__(self, spec):
        self.year_min = spec["year_min"]
        self.year_max = spec["year_max"]
        self.subjects = dict(spec["subjects"])
        self.actions = dict(spec["actions"])
        self.units = {k: tuple(v) for k, v in spec["units"].items()}
        self.scopes = dict(spec["scopes"])
        self.reserved = set(spec["reserved"]) | {m.lower() for m in MONTHS}
        self._check_dictionaries()
        self._rev_subject = {v: k for k, v in self.subjects.items()}
        self._rev_action = {v: k for k, v in self.actions.items()}
        self._rev_scope = {v: k for k, v in self.scopes.items()}
        self._rev_unit = {}
        for k, (sg, pl) in self.units.items():
            self._rev_unit[sg] = (k, False)
            self._rev_unit[pl] = (k, True)
        subj = _alt(self.subjects.values())
        subj_cap = _alt(_cap(s) for s in self.subjects.values())
        act = _alt(self.actions.values())
        units = _alt(self._rev_unit)
        plurals = _alt(pl for _, pl in self.units.values())
        scope = _alt(self.scopes.values())
        month = "(?P<month>" + "|".join(MONTHS) + ") (?P<year>[0-9]{4})"
        count = "(?P<count>[1-9][0-9]{0,5})"
        self._forms = {
            "P1": re.compile("(?P<subj>%s) (?P<act>%s) %s (?P<unit>%s) during %s in (?P<scope>%s)\\."
                             % (subj_cap, act, count, units, month, scope)),
            "N1": re.compile("(?P<subj>%s) (?P<act>%s) no (?P<unit>%s) during %s in (?P<scope>%s)\\."
                             % (subj_cap, act, plurals, month, scope)),
            "P2": re.compile("During %s, (?P<subj>%s) (?P<act>%s) %s (?P<unit>%s) in (?P<scope>%s)\\."
                             % (month, subj, act, count, units, scope)),
            "N2": re.compile("During %s, (?P<subj>%s) (?P<act>%s) no (?P<unit>%s) in (?P<scope>%s)\\."
                             % (month, subj, act, plurals, scope)),
        }

    def _check_dictionaries(self):
        seen = set()
        tokens = list(self.subjects.values()) + list(self.actions.values()) + list(self.scopes.values())
        for sg, pl in self.units.values():
            tokens += [sg, pl]
        for tok in tokens:
            if TOKEN_RE.fullmatch(tok) is None:
                raise GrammarError("token must be lowercase words")
            if self.reserved & set(tok.split(" ")):
                raise GrammarError("token contains a reserved word")
            if tok in seen:
                raise GrammarError("duplicate token")
            seen.add(tok)

    def format(self, prop, form):
        """Inverse formatter; form P1/P2 for positive, N1/N2 for negative propositions."""
        y, m = prop["period"].split("-")
        when = "%s %s" % (MONTHS[int(m) - 1], y)
        subj = self.subjects[prop["subject"]]
        act = self.actions[prop["action"]]
        scope = self.scopes[prop["scope"]]
        sg, pl = self.units[prop["unit"]]
        if prop["polarity"] == "NEG":
            if form == "N1":
                return "%s %s no %s during %s in %s." % (_cap(subj), act, pl, when, scope)
            if form == "N2":
                return "During %s, %s %s no %s in %s." % (when, subj, act, pl, scope)
        else:
            q = prop["quantity"]
            unit = sg if q == 1 else pl
            if form == "P1":
                return "%s %s %d %s during %s in %s." % (_cap(subj), act, q, unit, when, scope)
            if form == "P2":
                return "During %s, %s %s %d %s in %s." % (when, subj, act, q, unit, scope)
        raise GrammarError("form does not match polarity")

    def parse_all(self, text):
        """Every (form, proposition) reading of text; the grammar admits at most one."""
        out = []
        for form, rx in self._forms.items():
            m = rx.fullmatch(text)
            if m is None:
                continue
            year = int(m.group("year"))
            if not self.year_min <= year <= self.year_max:
                continue
            unit, plural = self._rev_unit[m.group("unit")]
            if form in ("P1", "P2"):
                q = int(m.group("count"))
                if plural != (q != 1):
                    continue
                pol = "POS"
            else:
                q, pol = 0, "NEG"
            subj_text = m.group("subj")
            subj_text = subj_text[:1].lower() + subj_text[1:] if form in ("P1", "N1") else subj_text
            out.append((form, {
                "subject": self._rev_subject[subj_text], "action": self._rev_action[m.group("act")],
                "relation": "EQ", "quantity": q, "unit": unit,
                "period": "%04d-%02d" % (year, MONTHS.index(m.group("month")) + 1),
                "scope": self._rev_scope[m.group("scope")], "polarity": pol}))
        return out

    def parse(self, text):
        readings = self.parse_all(text)
        return readings[0][1] if len(readings) == 1 else None
