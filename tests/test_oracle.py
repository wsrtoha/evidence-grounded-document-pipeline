"""Runs every row of tests/oracle_expected.json and compares the measured fields with the literal expectation."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import oracle_cases  # noqa: E402

with open(os.path.join(HERE, "oracle_expected.json"), encoding="ascii") as fh:
    ORACLE = json.load(fh)
with open(os.path.join(HERE, "oracle_errata.json"), encoding="ascii") as fh:
    ERRATA = json.load(fh)


def effective_rows():
    """Oracle rows with the published errata applied; every change is listed in tests/oracle_errata.json."""
    rows = []
    for row in ORACLE["cases"]:
        row = json.loads(json.dumps(row))
        for c in ERRATA["corrections"]:
            if c["id"] == row["id"]:
                assert row["expect"][c["field"]] == c["original"]
                row["expect"][c["field"]] = c["corrected"]
        rows.append(row)
    return rows + ERRATA["added"]


class OracleTest(unittest.TestCase):
    maxDiff = None


def _make(row):
    def test(self):
        self.assertEqual(oracle_cases.run_case(row), row["expect"])
    test.__doc__ = "%s %s" % (row["id"], row["label"])
    return test


for _row in effective_rows():
    setattr(OracleTest, "test_" + _row["id"].replace("-", "_"), _make(_row))


if __name__ == "__main__":
    unittest.main()
