"""Local export of a committed PACKAGE_VERIFIED package to a new directory under exports/.

Export never changes the stored package or its status. It refuses any existing target. A
noncooperating writer that creates an empty directory between the last check and the rename can
still have that empty directory replaced (POSIX rename semantics); no files are lost that way.
"""
import os
import sqlite3

from . import store
from .catalog import Builtins, is_hex64
from .common import BASENAME_RE, Fail, error
from .fsio import DIR_FLAGS, TooLarge, exists_entry, open_subdir, open_workspace, read_file
from .pipeline import Hooks, result, verify_package

WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


def write_all(writer, fd, data):
    """Write every byte; a call that reports no progress or a malformed count fails the export."""
    view = memoryview(data)
    while view:
        written = writer(fd, view)
        if type(written) is not int or not 0 < written <= len(view):
            raise OSError("invalid write count")
        view = view[written:]


def _cleanup(exports_fd, tmp, tmp_fd, names):
    for name in names:
        try:
            os.unlink(name, dir_fd=tmp_fd)
        except OSError:
            pass
    os.close(tmp_fd)
    try:
        os.rmdir(tmp, dir_fd=exports_fd)
    except OSError:
        pass


def export(ws_path, identity, target, hooks=None):
    hooks = hooks or Hooks()
    builtins = hooks.builtins or Builtins.load()
    if not is_hex64(identity):
        return result("ERROR", "UNKNOWN_IDENTITY")
    if type(target) is not str or BASENAME_RE.fullmatch(target) is None:
        return result("ERROR", "PATH_INVALID", identity=identity)
    try:
        ws_fd = open_workspace(ws_path, outcome="ERROR")
    except Fail as f:
        return result(f.outcome, f.reason)
    locks_fd = id_lock = exp_lock = conn = None
    try:
        locks_fd = open_subdir(ws_fd, "locks", "ERROR", create=True)
        id_lock = store.Lock(locks_fd, identity + ".lock")
        exp_lock = store.Lock(locks_fd, "export.lock")
        if not store.store_exists(ws_fd):
            return result("ERROR", "UNKNOWN_IDENTITY", identity=identity)
        conn = store.open_store(ws_fd, ws_path, create=False)
        digest, files = verify_package(conn, identity, builtins)
        exports_fd = open_subdir(ws_fd, "exports", "ERROR", create=True)
        try:
            return _export_files(exports_fd, files, target, identity, digest, hooks)
        finally:
            os.close(exports_fd)
    except Fail as f:
        return result(f.outcome, f.reason, identity=identity)
    except sqlite3.Error as exc:
        return store.db_failure(exc, identity)
    finally:
        if conn is not None:
            conn.close()
        for lk in (exp_lock, id_lock):
            if lk is not None:
                lk.release()
        if locks_fd is not None:
            os.close(locks_fd)
        os.close(ws_fd)


def _export_files(exports_fd, files, target, identity, digest, hooks):
    if exists_entry(exports_fd, target) is not None:
        raise error("EXPORT_TARGET_EXISTS")
    tmp = ".export-%s-%d-%s" % (identity[:16], os.getpid(), os.urandom(4).hex())
    try:
        os.mkdir(tmp, 0o700, dir_fd=exports_fd)
    except OSError:
        raise error("EXPORT_IO") from None
    tmp_fd = os.open(tmp, DIR_FLAGS, dir_fd=exports_fd)
    written = []
    writer = hooks.export_writer or os.write
    closer = hooks.export_close or os.close
    try:
        for name in sorted(files):
            fd = os.open(name, WRITE_FLAGS, 0o600, dir_fd=tmp_fd)
            written.append(name)
            try:
                write_all(writer, fd, files[name])
                os.fsync(fd)
            except BaseException:
                os.close(fd)
                raise
            closer(fd)
        os.fsync(tmp_fd)
        for name in sorted(files):
            if read_file(tmp_fd, name, len(files[name]) + 1) != files[name]:
                raise OSError("readback mismatch")
        if exists_entry(exports_fd, target) is not None:
            raise FileExistsError()
        os.rename(tmp, target, src_dir_fd=exports_fd, dst_dir_fd=exports_fd)
    except FileExistsError:
        _cleanup(exports_fd, tmp, tmp_fd, written)
        raise error("EXPORT_TARGET_EXISTS") from None
    except (OSError, TooLarge):
        _cleanup(exports_fd, tmp, tmp_fd, written)
        raise error("EXPORT_IO") from None
    os.close(tmp_fd)
    try:
        os.fsync(exports_fd)
    except OSError:
        return result("ERROR", "EXPORT_DURABILITY_UNCERTAIN", identity=identity)
    return result("EXPORTED", "EXPORTED", identity=identity, manifest_digest=digest, target=target,
                  files=sorted(files))
