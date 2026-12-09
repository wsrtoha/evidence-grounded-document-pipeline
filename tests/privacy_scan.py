#!/usr/bin/env python3
"""Privacy scan: fails on anything that looks like a real identifier, personal data or private material.

Adapted from the author's earlier public reference repositories.
Checks (each proven by --self-test):
  P-1 cloud-drive or document URLs, and drive-style object ids (33+ url-safe chars starting with 1)
  P-2 e-mail addresses
  P-3 chat-bot tokens and group chat ids
  P-4 internal coordination identifiers: message ids of the author's private coordination folders and internal
      reviewer or chat references. The patterns are assembled at run time from fragments, so the identifiers
      themselves never appear in this repository.
  P-5 denylisted personal, employer and private-project terms, loaded only from the private file named by
      the PRIVACY_DENYLIST environment variable (never committed; compared by sha256). Exempt from P-5 are only
      the exact, owner-approved public attribution lines listed in APPROVED_LINES, each pinned to one file by
      the sha256 of the whole stripped line. The same text in another file, any edited line, or a denylisted
      word anywhere else still fails (proven by --self-test).
  P-6 private keys and generic secret assignments
  P-7 absolute personal home-directory paths
Files: inside a git work tree only tracked files are scanned (git ls-files), so local metadata such as
FETCH_HEAD cannot cause false positives; outside git every file except .git and caches is scanned. Every
file that decodes as UTF-8 is scanned, whatever its name or extension (extensionless files included);
files that do not decode are reported as skipped binary files, never silently ignored.
Usage: python3 tests/privacy_scan.py [--self-test]
"""
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "__pycache__"}
SELF = "tests/privacy_scan.py"

PATTERNS = [
    ("P-1", re.compile(r"https?://(drive|docs)\.google\.com/\S+|(?<![A-Za-z0-9_-])1[A-Za-z0-9_-]{32,43}(?![A-Za-z0-9_-])")),
    ("P-2", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("P-3", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b|(?<!\d)-100\d{10}(?!\d)")),
    ("P-4", re.compile("|".join([r"\bMB" + r"R?-20\d{6}", r"\bG" + r"H-P" + r"12\b", r"\bC" + r"PB-[A-Z]",
                                 r"(?<![\d.])1" + r"2\.(?:0" + r"3|1" + r"5)(?![\d.])"]))),
    ("P-6", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:\b(api[_-]?key|secret|password|token)\b\s*[:=]\s*['\"][^'\"]{8,}['\"])")),
    ("P-7", re.compile(r"/home/(?!runner\b)[a-z][a-z0-9_-]*/|/Users/[A-Za-z][^/\s]*/|[A-Za-z]:\\\\?Users\\\\?[A-Za-z]")),
]
DENY_SHA256 = set()
_deny = os.environ.get("PRIVACY_DENYLIST")
if _deny and Path(_deny).is_file():
    DENY_SHA256 = {hashlib.sha256(l.strip().lower().encode()).hexdigest() for l in Path(_deny).read_text().splitlines()
                   if l.strip() and not l.startswith("#")}
WORD = re.compile(r"[A-Za-z][A-Za-z'-]{2,}")
# (file, sha256 of the exact stripped line). Empty: the approved authorship line has no denylisted term, so it
# needs no exemption; any addition needs the owner's decision.
APPROVED_LINES = set()
BINARY = []


def files(root: Path):
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
        listed = [root / p for p in out.stdout.decode().split("\0") if p]
        if listed:
            for p in sorted(listed):
                if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS):
                    yield p
            return
    except (OSError, subprocess.CalledProcessError):
        pass
    for p in sorted(root.rglob("*")):
        if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS):
            yield p


def scan(root: Path) -> list:
    hits = []
    for p in files(root):
        rel = p.relative_to(root).as_posix()
        try:
            text = p.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            if rel not in BINARY:
                BINARY.append(rel)
            continue
        for cid, rx in PATTERNS:
            if rel == SELF:
                continue
            for m in rx.finditer(text):
                if cid == "P-1" and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", m.group(0)):
                    continue   # lower-case hex of commit/content-hash length (pinned actions, sha256), not a drive id
                hits.append((cid, rel, m.group(0)[:12] + "…"))
        for n, line in enumerate(text.splitlines(), 1):
            if (rel, hashlib.sha256(line.strip().encode()).hexdigest()) in APPROVED_LINES:
                continue
            for w in set(WORD.findall(line)):
                if hashlib.sha256(w.lower().encode()).hexdigest() in DENY_SHA256:
                    hits.append(("P-5", f"{rel}:{n}", "denylisted term"))
    return hits


def self_test() -> bool:
    samples = {
        "P-1": "see https://drive.google.com/file/d/x/view and id 1AbCdEfGhIjKlMnOpQrStUvWxYz012345",
        "P-2": "mail someone@example.org",
        "P-3": "bot 123456789:" + "A" * 35,
        "P-4": "reply to " + "M" + "B-20261110-0001 and " + "1" + "2." + "15",
        "P-6": 'api_key = "abcdefghijklmnop"',
        "P-7": "file at /home/someone/project/x",
    }
    ok = True
    for cid, s in samples.items():
        with tempfile.TemporaryDirectory() as d:
            Path(d, "x.md").write_text(s)
            got = {h[0] for h in scan(Path(d))}
            ok &= cid in got
            print(f"self-test {cid}: {'detected' if cid in got else 'MISSED'}")
    with tempfile.TemporaryDirectory() as d:
        probe = hashlib.sha256(b"zzprobeword").hexdigest()
        approved = "Copyright 2030 Zzprobeword Example"
        allow = ("approved.md", hashlib.sha256(approved.encode()).hexdigest())
        added = probe not in DENY_SHA256
        DENY_SHA256.add(probe)
        APPROVED_LINES.add(allow)
        Path(d, "approved.md").write_text(approved + "\n")
        exact_ok = "P-5" not in {h[0] for h in scan(Path(d))}
        Path(d, "unrelated.md").write_text(approved + "\nhttps://github.com/zzprobeword/private-repo\n")
        other_file = sorted(h[1] for h in scan(Path(d)) if h[0] == "P-5") == ["unrelated.md:1", "unrelated.md:2"]
        Path(d, "unrelated.md").unlink()
        Path(d, "approved.md").write_text(approved + ".\n")
        edited = "P-5" in {h[0] for h in scan(Path(d))}
        APPROVED_LINES.discard(allow)
        if added:
            DENY_SHA256.discard(probe)
        word = exact_ok and other_file and edited
    ok &= word
    print(f"self-test P-5: {'exact approved line only; same text elsewhere, URL and edited line detected' if word else 'MISSED'} (private list {'loaded: %d terms' % len(DENY_SHA256) if DENY_SHA256 else 'not configured'})")
    with tempfile.TemporaryDirectory() as d:
        Path(d, "NOEXTENSION").write_text("mail someone@example.org")
        ext = "P-2" in {h[0] for h in scan(Path(d))}
        ok &= ext
        print(f"self-test extensionless file: {'detected' if ext else 'MISSED'}")
    with tempfile.TemporaryDirectory() as d:
        Path(d, "x.md").write_text("synthetic E-001 T-003 scope lab sha256=" + "a" * 64 + " pinned@" + ("0123456789abcdef" * 3)[:40]
                                   + " runner path /home/runner/work/x")
        clean = scan(Path(d)) == []
        ok &= clean
        print(f"self-test clean synthetic sample: {'no hits' if clean else 'FALSE POSITIVE'}")
    return ok


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(0 if self_test() else 1)
    hits = scan(ROOT)
    for h in hits:
        print("FINDING", *h)
    print(f"P-5 private denylist: {'%d terms' % len(DENY_SHA256) if DENY_SHA256 else 'not configured (public run)'}")
    print(f"{sum(1 for _ in files(ROOT)) - len(BINARY)} text files scanned (extensionless included), "
          f"{len(BINARY)} binary skipped{': ' + ', '.join(BINARY) if BINARY else ''}, {len(hits)} finding(s)")
    sys.exit(1 if hits else 0)
