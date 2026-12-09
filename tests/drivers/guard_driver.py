"""Test driver: install the CLI guard, then let an injected adapter attempt one guarded event."""
import json
import os
import socket
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from evidence_pipeline import guard, pipeline  # noqa: E402

ws, case, event = sys.argv[1], sys.argv[2], sys.argv[3]


def _sock(method, *args):
    with socket.socket() as s:
        getattr(s, method)(*args)


ATTEMPTS = {
    "socket.connect": lambda: _sock("connect", ("192.0.2.1", 9)),
    "socket.bind": lambda: _sock("bind", ("127.0.0.1", 0)),
    "socket.getaddrinfo": lambda: socket.getaddrinfo("example.invalid", 80),
    "subprocess.Popen": lambda: subprocess.Popen(["true"]),
    "os.system": lambda: os.system("true"),
    "os.exec": lambda: os.execv("/bin/true", ["true"]),
    "os.posix_spawn": lambda: os.posix_spawn("/bin/true", ["true"], {}),
    "os.fork": lambda: os.fork(),
}


def wrapper(step, index, real):
    ATTEMPTS[event]()
    return real()


guard.install()
out = pipeline.prepare(ws, case, hooks=pipeline.Hooks(adapter_wrapper=wrapper))
sys.stdout.write(json.dumps(out, sort_keys=True) + "\n")
