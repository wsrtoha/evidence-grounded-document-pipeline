"""Regression tests for defects found before delivery and in review (see docs/review-history.md).

The review findings F-01 and F-02 are covered by oracle rows case-134 to case-161 in tests/oracle_errata.json.
The tests below add the exact size boundaries for F-02.
"""
import json
import os
import sqlite3
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import harness  # noqa: E402
from evidence_pipeline import cli, exporter, pipeline, store  # noqa: E402


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.ws = harness.workspace()

    def tearDown(self):
        harness.remove(self.ws)

    def test_r1_unexpected_adapter_exception_is_a_contract_error(self):
        harness.write_case(self.ws, "a")

        def boom(step, index, real):
            raise KeyError("scripted adapter fault")
        res = harness.run(self.ws, "a", adapter_wrapper=boom)
        self.assertEqual((res["outcome"], res["reason"]), ("ERROR", "ADAPTER_CONTRACT"))
        self.assertEqual(res["counters"], {"reserved": 1, "attempted": 1, "completed": 0})

    def test_r2_only_contention_maps_to_store_busy(self):
        self.assertEqual(store.db_failure(sqlite3.OperationalError("database is locked"))["reason"], "STORE_BUSY")
        self.assertEqual(store.db_failure(sqlite3.OperationalError("disk I/O error")),
                         {"outcome": "ERROR", "reason": "STORE_IO"})

    def test_r3_oversized_export_readback_cleans_up(self):
        harness.write_case(self.ws, "a")
        ident = harness.run(self.ws, "a")["identity"]

        def doubled(fd, view):
            os.write(fd, bytes(view))
            os.write(fd, bytes(view))
            return len(view)
        res = exporter.export(self.ws, ident, "out", hooks=pipeline.Hooks(export_writer=doubled))
        self.assertEqual((res["outcome"], res["reason"]), ("ERROR", "EXPORT_IO"))
        self.assertEqual(os.listdir(os.path.join(self.ws, "exports")), [])

    def test_r4_temp_directory_names_do_not_collide(self):
        harness.write_case(self.ws, "a")
        ident = harness.run(self.ws, "a")["identity"]
        names = set()
        real_mkdir = os.mkdir

        def spy(path, mode=0o777, *, dir_fd=None):
            names.add(path)
            return real_mkdir(path, mode, dir_fd=dir_fd)
        os.mkdir = spy
        try:
            for target in ("x1", "x2"):
                self.assertEqual(exporter.export(self.ws, ident, target)["outcome"], "EXPORTED")
        finally:
            os.mkdir = real_mkdir
        temps = [n for n in names if n.startswith(".export-")]
        self.assertEqual(len(temps), 2)
        self.assertEqual(len(set(temps)), 2)

    def test_r5_cli_reports_unexpected_failures_without_traceback(self):
        real = pipeline.prepare
        pipeline.prepare = lambda *a, **k: 1 / 0
        r, w = os.pipe()
        saved = os.dup(1)
        try:
            os.dup2(w, 1)
            code = cli.main(["--workspace", self.ws, "prepare", "a"])
        finally:
            os.dup2(saved, 1)
            os.close(saved)
            os.close(w)
            pipeline.prepare = real
        with os.fdopen(r, "rb") as fh:
            out = json.loads(fh.read())
        self.assertEqual(code, 2)
        self.assertEqual((out["outcome"], out["reason"]), ("ERROR", "INTERNAL_ERROR"))


class StoreBoundTests(unittest.TestCase):
    """F-02: stored sizes are checked in SQL before any BLOB is read, with exact boundaries."""

    def test_f02_size_boundaries(self):
        limit = store.BLOB_LIMIT
        self.assertTrue(store.check_sizes([("blob", limit)]))
        self.assertFalse(store.check_sizes([("blob", limit + 1)]))
        self.assertTrue(store.check_sizes([("blob", limit - 1), ("blob", 1)]))
        self.assertFalse(store.check_sizes([("blob", limit), ("blob", 1)]))
        self.assertFalse(store.check_sizes([("text", 3)]))
        self.assertFalse(store.check_sizes([("null", None)]))
        self.assertTrue(store.check_sizes([("blob", 0)]))

    def _package(self, ws, **kw):
        harness.write_case(ws, "a", **kw)
        return harness.run(ws, "a")

    def test_f02_row_count_boundary(self):
        ws = harness.workspace()
        try:
            res = self._package(ws, addendum_state="REQUIRED", scenario="s-addendum", addendum_required=["f-h08"])
            self.assertEqual(res["outcome"], "PACKAGE_VERIFIED")
            conn = sqlite3.connect(os.path.join(ws, "store.sqlite3"))
            try:
                n = conn.execute("SELECT count(*) FROM package_files").fetchone()[0]
                self.assertEqual(n, store.PACKAGE_FILE_LIMIT)
                self.assertEqual(len(store.load_package_files(conn, res["identity"])), n)
                with conn:
                    conn.execute("DROP TRIGGER files_no_update")
                    conn.execute("INSERT INTO package_files VALUES(?,?,?,?,?)", (res["identity"], "z.bin", 0, "0" * 64, b""))
                with self.assertRaises(pipeline.Fail) as ctx:
                    store.load_package_files(conn, res["identity"])
                self.assertEqual(ctx.exception.reason, "STORE_INTEGRITY")
            finally:
                conn.close()
        finally:
            harness.remove(ws)

    def test_f02_declared_length_must_equal_stored_length(self):
        ws = harness.workspace()
        try:
            res = self._package(ws)
            conn = sqlite3.connect(os.path.join(ws, "store.sqlite3"))
            try:
                with conn:
                    conn.execute("DROP TRIGGER files_no_update")
                    conn.execute("UPDATE package_files SET length=length+1 WHERE name='report.txt'")
                with self.assertRaises(pipeline.Fail):
                    store.load_package_files(conn, res["identity"])
            finally:
                conn.close()
        finally:
            harness.remove(ws)


if __name__ == "__main__":
    unittest.main()
