"""Path-safe local file access: directory descriptors, no symlinks, regular files, bounded reads."""
import errno
import os
import stat

from .common import BASENAME_RE, Fail

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class TooLarge(Exception):
    pass


def platform_supported():
    return (os.name == "posix" and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
            and os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd
            and os.mkdir in os.supports_dir_fd and os.rename in os.supports_dir_fd)


def open_workspace(path, outcome="REJECTED"):
    """Open the workspace root; it must be a private directory owned by this user."""
    try:
        fd = os.open(path, DIR_FLAGS)
    except OSError:
        raise Fail(outcome, "PATH_INVALID") from None
    st = os.fstat(fd)
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        os.close(fd)
        raise Fail(outcome, "PATH_INVALID")
    return fd


def open_subdir(parent_fd, name, outcome="REJECTED", create=False):
    if BASENAME_RE.fullmatch(name) is None:
        raise Fail(outcome, "PATH_INVALID")
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
        except OSError:
            raise Fail(outcome, "PATH_INVALID") from None
    try:
        fd = os.open(name, DIR_FLAGS, dir_fd=parent_fd)
    except OSError:
        raise Fail(outcome, "PATH_INVALID") from None
    st = os.fstat(fd)
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        os.close(fd)
        raise Fail(outcome, "PATH_INVALID")
    return fd


def list_entries(dir_fd):
    """Return {name: kind} with kind in FILE, DIR, OTHER; symlinks and specials are OTHER."""
    out = {}
    with os.scandir(dir_fd) as it:
        for entry in it:
            st = os.stat(entry.name, dir_fd=dir_fd, follow_symlinks=False)
            if stat.S_ISREG(st.st_mode):
                out[entry.name] = "FILE"
            elif stat.S_ISDIR(st.st_mode):
                out[entry.name] = "DIR"
            else:
                out[entry.name] = "OTHER"
    return out


def read_file(dir_fd, name, limit):
    """Read a regular file through dir_fd; raise TooLarge past limit, OSError on unsafe paths."""
    fd = os.open(name, READ_FLAGS, dir_fd=dir_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        if st.st_size > limit:
            raise TooLarge()
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > limit:
                raise TooLarge()
        return b"".join(chunks)
    finally:
        os.close(fd)


def exists_entry(dir_fd, name):
    try:
        return os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
