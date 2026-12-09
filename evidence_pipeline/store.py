"""SQLite store: working checkpoints and reservations, immutable outcomes and packages, locks."""
import fcntl
import json
import os
import sqlite3
import stat

from .common import Fail, canonical, error, sha256

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(identity TEXT PRIMARY KEY, case_id TEXT NOT NULL, input_raw_sha256 TEXT NOT NULL,
  retry_used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS attempts(identity TEXT NOT NULL REFERENCES runs(identity), seq INTEGER NOT NULL,
  step TEXT NOT NULL, state TEXT NOT NULL, response BLOB, PRIMARY KEY(identity, seq));
CREATE TABLE IF NOT EXISTS outcomes(identity TEXT PRIMARY KEY, case_id TEXT NOT NULL, status TEXT NOT NULL,
  reason TEXT NOT NULL, counters TEXT NOT NULL, report BLOB NOT NULL, text BLOB NOT NULL, ir BLOB NOT NULL,
  record_digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS packages(identity TEXT PRIMARY KEY REFERENCES outcomes(identity),
  manifest_digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS package_files(identity TEXT NOT NULL REFERENCES packages(identity), name TEXT NOT NULL,
  length INTEGER NOT NULL, sha256 TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY(identity, name));
CREATE TRIGGER IF NOT EXISTS outcomes_no_update BEFORE UPDATE ON outcomes BEGIN SELECT RAISE(ABORT, 'immutable'); END;
CREATE TRIGGER IF NOT EXISTS outcomes_no_delete BEFORE DELETE ON outcomes BEGIN SELECT RAISE(ABORT, 'immutable'); END;
CREATE TRIGGER IF NOT EXISTS packages_no_update BEFORE UPDATE ON packages BEGIN SELECT RAISE(ABORT, 'immutable'); END;
CREATE TRIGGER IF NOT EXISTS packages_no_delete BEFORE DELETE ON packages BEGIN SELECT RAISE(ABORT, 'immutable'); END;
CREATE TRIGGER IF NOT EXISTS files_no_update BEFORE UPDATE ON package_files BEGIN SELECT RAISE(ABORT, 'immutable'); END;
CREATE TRIGGER IF NOT EXISTS files_no_delete BEFORE DELETE ON package_files BEGIN SELECT RAISE(ABORT, 'immutable'); END;
"""
BUSY_MS = 2000
DB_NAME = "store.sqlite3"
DONE_STATES = ("OK", "TRANSIENT", "CONTRACT", "GUARD")


def busy():
    return Fail("HOLD", "STORE_BUSY", terminal=False)


class Lock:
    """Non-blocking Linux flock on a file under the workspace locks directory."""

    def __init__(self, locks_fd, name):
        self.fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=locks_fd)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self.fd)
            self.fd = None
            raise busy() from None

    def release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def db_failure(exc, identity=None):
    """Map an unexpected SQLite error: contention is invocation HOLD/STORE_BUSY, anything else ERROR/STORE_IO."""
    text = str(exc).lower()
    out = {"outcome": "HOLD", "reason": "STORE_BUSY"} if ("locked" in text or "busy" in text) else \
        {"outcome": "ERROR", "reason": "STORE_IO"}
    if identity:
        out["identity"] = identity
    return out


def store_exists(ws_fd):
    try:
        st = os.stat(DB_NAME, dir_fd=ws_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return stat.S_ISREG(st.st_mode)


def open_store(ws_fd, ws_path, outcome="ERROR", create=True):
    try:
        st = os.stat(DB_NAME, dir_fd=ws_fd, follow_symlinks=False)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise Fail(outcome, "PATH_INVALID")
    except FileNotFoundError:
        if not create:
            raise Fail("ERROR", "UNKNOWN_IDENTITY") from None
        fd = os.open(DB_NAME, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=ws_fd)
        os.close(fd)
    try:
        conn = sqlite3.connect(os.path.join(ws_path, DB_NAME), timeout=BUSY_MS / 1000.0, isolation_level=None)
    except sqlite3.Error:
        raise Fail("IO", "STORE_UNREADABLE") from None
    try:
        conn.execute("PRAGMA busy_timeout=%d" % BUSY_MS)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA journal_mode=DELETE").fetchall()
        conn.execute("PRAGMA synchronous=FULL")
        conn.executescript(SCHEMA)
    except sqlite3.OperationalError as exc:
        conn.close()
        if "locked" in str(exc) or "busy" in str(exc):
            raise busy() from None
        raise Fail("IO", "STORE_UNREADABLE") from None
    except sqlite3.DatabaseError:
        conn.close()
        raise Fail("IO", "STORE_UNREADABLE") from None
    return conn


def tx(conn, fn):
    """Run fn(conn) inside BEGIN IMMEDIATE/COMMIT; contention becomes invocation HOLD/STORE_BUSY."""
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        raise busy() from None
    try:
        out = fn(conn)
        conn.execute("COMMIT")
        return out
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


def counters(conn, identity):
    rows = conn.execute("SELECT state FROM attempts WHERE identity=?", (identity,)).fetchall()
    return {"reserved": len(rows), "attempted": sum(1 for (s,) in rows if s in DONE_STATES),
            "completed": sum(1 for (s,) in rows if s == "OK")}


def record_digest(identity, case_id, status, reason, counters_text, report, text, ir):
    return sha256(canonical({"identity": identity, "case_id": case_id, "status": status, "reason": reason,
                             "counters": counters_text, "report": sha256(report), "text": sha256(text),
                             "ir": sha256(ir)}))


def insert_outcome(conn, identity, case_id, status, reason, ctr, report=b"", text=b"", ir=b""):
    ctext = canonical(ctr).decode("ascii")
    conn.execute("INSERT INTO outcomes VALUES(?,?,?,?,?,?,?,?,?)",
                 (identity, case_id, status, reason, ctext, report, text, ir,
                  record_digest(identity, case_id, status, reason, ctext, report, text, ir)))


BLOB_LIMIT = 2 * 1024 * 1024
PACKAGE_FILE_LIMIT = 4


def check_sizes(sizes, limit=BLOB_LIMIT):
    """Check stored sizes before any value is read: each must be a BLOB within the limit, and so must their total."""
    total = 0
    for kind, size in sizes:
        if kind != "blob" or type(size) is not int or size > limit:
            return False
        total += size
    return total <= limit


def load_outcome(conn, identity):
    sizes = conn.execute("SELECT typeof(report),length(report),typeof(text),length(text),typeof(ir),length(ir) "
                         "FROM outcomes WHERE identity=?", (identity,)).fetchone()
    if sizes is None:
        return None
    if not check_sizes(list(zip(sizes[0::2], sizes[1::2]))):
        raise error("STORE_INTEGRITY")
    row = conn.execute("SELECT case_id,status,reason,counters,report,text,ir,record_digest FROM outcomes WHERE identity=?",
                       (identity,)).fetchone()
    if row is None:
        return None
    case_id, status, reason, ctext, report, text, ir, digest = row
    if record_digest(identity, case_id, status, reason, ctext, bytes(report), bytes(text), bytes(ir)) != digest:
        raise error("STORE_INTEGRITY")
    return {"case_id": case_id, "status": status, "reason": reason, "counters": json.loads(ctext),
            "report": bytes(report), "text": bytes(text), "ir": bytes(ir)}


def load_package_files(conn, identity):
    """Package rows, bounded by row count and by declared and actual BLOB sizes before any data is read."""
    count = conn.execute("SELECT count(*) FROM package_files WHERE identity=?", (identity,)).fetchone()[0]
    if count == 0 or count > PACKAGE_FILE_LIMIT:
        raise error("STORE_INTEGRITY")
    meta = conn.execute("SELECT name,length,typeof(data),length(data) FROM package_files WHERE identity=? ORDER BY name",
                        (identity,)).fetchall()
    if not check_sizes([(kind, size) for (_, _, kind, size) in meta]) or any(length != size for (_, length, _, size) in meta):
        raise error("STORE_INTEGRITY")
    files = {}
    for name, digest, data in conn.execute("SELECT name,sha256,data FROM package_files WHERE identity=? ORDER BY name",
                                           (identity,)):
        data = bytes(data)
        if sha256(data) != digest:
            raise error("STORE_INTEGRITY")
        files[name] = data
    return files
