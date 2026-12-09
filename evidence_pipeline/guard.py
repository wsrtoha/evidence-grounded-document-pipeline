"""In-process audit-hook guard for the real CLI process. It is not a sandbox or OS isolation."""
import sys

GUARDED = frozenset(("socket.connect", "socket.bind", "socket.getaddrinfo", "subprocess.Popen", "os.system",
                     "os.exec", "os.posix_spawn", "os.fork"))


class GuardDenied(PermissionError):
    pass


def _hook(event, _args):
    if event in GUARDED:
        raise GuardDenied(event)


def install():
    """Install once; an audit hook cannot be removed for the life of the process."""
    sys.addaudithook(_hook)
