# Test coverage

## Suites

| Suite | Tests | What it checks |
|---|---|---|
| `tests/test_oracle.py` | 186 | One test per row of `tests/oracle_expected.json` plus the 54 rows added in `tests/oracle_errata.json` |
| `tests/test_units.py` | 20 | Grammar uniqueness and round trip, strict JSON, every state-transition pair, pinned data digests, module boundaries, generated README diagram |
| `tests/test_regressions.py` | 8 | Defects the author found before delivery, and the exact size boundaries for review finding F-02 (see [review-history.md](review-history.md)) |

214 tests in all. On CPython 3.11, 3.12 and 3.13 all 214 pass when detect-secrets 1.5.0 is on PATH. Without it, the credential-gate row is skipped.

## Expected outcomes first

`tests/oracle_expected.json` holds the literal expected result of every row. That covers the outcome, reason code and exit code, the call counters (reserved, attempted, completed), the package file set and the status and reason codes of each named block. It was fixed before the first implementation run. Case identifiers were renumbered for publication without changing any expectation.

The first run matched 129 of 132 rows. The three differences:

- One row needed a measurement the test harness did not take yet (same identity and bytes after reordering). The harness was extended; the expectation did not change.
- The credential-gate row needed the reviewed scan baseline, which is built on the final tree.
- One row was wrong. It expected a depth rejection for a 200,000-byte input, but the 64 KiB size bound is checked first, so the input is rejected for its size. The oracle file was not edited. The correction and the reason are in `tests/oracle_errata.json`, together with a new row that tests depth within the size bound; its expectation was written before it ran.

## Rows added after the first review

The first review found two defects (see [review-history.md](review-history.md)). Before any fix, 29 rows were appended to `tests/oracle_errata.json` with literal expectations, and 24 of them failed on the unchanged v0.1.0 code. Seven rows cover checkpoints around a failed or transient call: an interruption at the reviewer's point, and stored states from the older build. Twenty-one rows change one or more manifest fields, the file set or a stored size while keeping every local length and hash consistent. One row checks the result of an export with a short-progress writer apart from the stored package state.

## Rows added after the second review

The second review found that a stored report could carry an invalid block status or an extra field and still pass (see [review-history.md](review-history.md)). Before the fix, 24 rows were appended, and 17 of them failed on the unchanged v0.1.1 code. Twenty-two rows change one or more fields of the stored report, the stored draft or the outcome counters while keeping every local length, hash and record digest consistent. Two rows check that valid packages with a repair or an addendum still pass on reuse and inspect.

## How each row runs

| Label | Rows | Meaning |
|---|---|---|
| IN_PROCESS | 85 | Library call on a fresh private workspace |
| INJECTED | 81 | Internal injection API (changed built-in data for tests only, simulated crash points, faulty renderer or writer). The CLI has no flags or environment variables for any of this. |
| REAL_PROCESS | 19 | Real subprocesses. They cover the CLI itself, a second process holding a lock, a SIGKILL during an adapter call with a real restart, the audit-hook guard, and closed or broken standard streams. |
| CI_GATE | 1 | Credential-scan gate: positive controls in both modes, a new finding fails, the reviewed tree passes, no stale baseline entry |

The SIGKILL rows use a test driver that pauses inside an injected adapter call so the test can kill a real process at a known point. The kill and the restart are real; the pause is test code.

## Bounds

Each explicit bound is tested at N and N+1. The bounds are `case.json` bytes, `untrusted_text` characters, integer digits and claim-text characters; factual and total blocks per document; findings per block and per envelope; envelope bytes; sources and facts per corpus; and nesting depth. The 2 MiB package bound cannot be reached with valid inputs, so it is tested with a lower injected limit. Stored values are checked in SQL before any is read. Each must be a BLOB of at most 2 MiB, their sum may not exceed 2 MiB, and a package has at most 4 rows. Unit tests cover the limit and one over, and oracle rows cover an oversized file, an oversized outcome field, a text-typed value and 65 extra rows.

## Demonstrations

`demo/run_demos.py` runs 15 checks and writes `results.json` and `summary.md`. The committed results in `demo/results/` are byte-identical across CPython 3.11, 3.12 and 3.13, and CI compares them on every run. Byte parity covers stdout JSON, exported files, `report.json` and `manifest.json`. The SQLite file is not compared; its layout depends on the SQLite version.

## Not covered

- Behavior on platforms other than Linux (refused by design).
- Hostile processes of the same user, power loss and network filesystems.
- A write that blocks inside the operating system.
- The 2 MiB package bound with real data (lower injected limit only).
