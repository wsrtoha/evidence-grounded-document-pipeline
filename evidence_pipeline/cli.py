"""Command line: prepare, inspect and export. One JSON object on stdout; fixed messages on stderr."""
import argparse
import os

from . import exporter, pipeline
from .common import canonical

EXIT = {"PACKAGE_VERIFIED": 0, "EXPORTED": 0, "REJECTED": 2, "ERROR": 2, "HOLD": 3, "PARTIAL": 3, "IO": 1}
USAGE = 64


class UsageError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError()


def build_parser():
    p = Parser(prog="python -m evidence_pipeline", description="Offline evidence-grounded document pipeline.")
    p.add_argument("--workspace", required=True, metavar="ROOT")
    sub = p.add_subparsers(dest="command", required=True, parser_class=Parser)
    pr = sub.add_parser("prepare")
    pr.add_argument("case")
    pr.add_argument("--resume", action="store_true")
    ins = sub.add_parser("inspect")
    ins.add_argument("identity")
    ex = sub.add_parser("export")
    ex.add_argument("identity")
    ex.add_argument("target")
    return p


def _fd_open(fd):
    try:
        os.fstat(fd)
        return True
    except OSError:
        return False


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if type(written) is not int or not 0 < written <= len(view):
            raise OSError("invalid write count")
        view = view[written:]


def _occupy(fd):
    """Put /dev/null on a closed standard descriptor so no later open() can take its number."""
    null = os.open(os.devnull, os.O_RDWR | os.O_CLOEXEC)
    if null != fd:
        os.dup2(null, fd, inheritable=False)
        os.close(null)


def main(argv=None):
    stdout_ok = _fd_open(1)
    stderr_ok = _fd_open(2)
    for fd in (0, 1, 2):
        if not _fd_open(fd):
            _occupy(fd)
    try:
        args = build_parser().parse_args(argv)
    except UsageError:
        if not stderr_ok:
            return 1
        try:
            _write_all(2, b"usage: python -m evidence_pipeline --workspace ROOT {prepare CASE [--resume] | inspect IDENTITY | export IDENTITY TARGET}\n")
        except OSError:
            return 1
        return USAGE
    if not stdout_ok:
        return 1
    try:
        if args.command == "prepare":
            out = pipeline.prepare(args.workspace, args.case, resume=args.resume)
        elif args.command == "inspect":
            out = pipeline.inspect(args.workspace, args.identity)
        else:
            out = exporter.export(args.workspace, args.identity, args.target)
    except Exception:
        out = {"outcome": "ERROR", "reason": "INTERNAL_ERROR"}
    out = dict(out, command=args.command)
    code = EXIT.get(out["outcome"], 2)
    try:
        _write_all(1, canonical({k: v for k, v in out.items() if v is not None}))
    except OSError:
        return 1
    return code
