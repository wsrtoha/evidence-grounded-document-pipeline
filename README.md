# Evidence-Grounded Document Pipeline (synthetic catalog)

[![ci](https://github.com/wsrtoha/evidence-grounded-document-pipeline/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/wsrtoha/evidence-grounded-document-pipeline/actions/workflows/ci.yml?query=branch%3Amain)

An offline pipeline that turns a structured brief into short plain-text documents whose every factual sentence is checked against a pinned synthetic fact catalog. The example is a fictional community seed library: a REPORT (inventory bulletin) and an optional ADDENDUM (catalog addendum).

A scripted author proposes a draft and a scripted reviewer comments on it. Both are simulated, and their output is treated as untrusted. The pipeline parses every factual sentence with a small closed grammar and compares it with the fact it cites. It allows one repair, renders the text, reads the bytes back independently and stores the result in SQLite. A package is exportable only when every check passes.

It runs on the Python 3.11+ standard library on Linux. No network, no live models, no external services.

> **Scope and maturity.** This is a reference implementation on invented data. "Verified" here means one thing only: each sentence matches an eligible fact in the pinned synthetic catalog. It says nothing about truth, accuracy or real-world records, and it does not prevent model hallucination in general. `PACKAGE_VERIFIED` is a technical status of a local package. It is not an approval, a sign-off or a clearance, and export is only a local file copy.

## Example in action

The demonstrations run the scripted author and reviewer against the built-in synthetic catalog and record where each case ends. They run offline:

```
python3 demo/run_demos.py /tmp/egdp-demo
```

Excerpt (rows verified-report, contradicted-count-on-required-fact, malformed-author-output, partial-not-exportable) from the committed [`demo/results/summary.md`](demo/results/summary.md):

| Demo | Expected | Actual | Calls (reserved/attempted/completed) | Check |
|---|---|---|---|---|
| verified-report | PACKAGE_VERIFIED / VERIFIED | PACKAGE_VERIFIED / VERIFIED | 2/2/2 | PASS |
| contradicted-count-on-required-fact | HOLD / COVERAGE_GAP | HOLD / COVERAGE_GAP | 2/2/2 | PASS |
| malformed-author-output | ERROR / ADAPTER_CONTRACT | ERROR / ADAPTER_CONTRACT | 1/1/0 | PASS |
| partial-not-exportable | ERROR / NOT_EXPORTABLE | ERROR / NOT_EXPORTABLE | - | PASS |

Full run: 15 of 15 checks PASS. PACKAGE_VERIFIED means verified against the synthetic catalog, nothing more.

## Architecture

```mermaid
flowchart TD
  CASE[/"case directory<br/>case.json + pinned source files"/] --> L[strict loader<br/>bytes, ASCII, depth, schema]
  L -- defect --> J[REJECTED<br/>no store write]
  L --> PIN[pinned catalog<br/>corpus, policy, grammar, templates, scenarios]
  PIN --> PL[plan + identity]
  PL --> A[scripted author<br/>untrusted draft envelope]
  A --> V[deterministic verifier<br/>status per block, coverage]
  V --> R[scripted reviewer<br/>decision per block]
  R -- blocked, repair available --> A
  R -- blocked --> H[HOLD<br/>diagnostic record]
  R -- all checks pass --> T[text renderer]
  T --> RB[independent readback]
  RB -- mismatch --> E[ERROR]
  RB --> DB[(SQLite store<br/>immutable package rows)]
  DB --> X[local export<br/>new directory under exports/]
```

Source: [`architecture/components.mmd`](architecture/components.mmd).

### States

Generated from the transition table in [`evidence_pipeline/transitions.py`](evidence_pipeline/transitions.py); a test checks that this block equals the generator output.

```mermaid
stateDiagram-v2
    [*] --> RECEIVED
    RECEIVED --> VALIDATED: valid strict input and pinned corpus
    RECEIVED --> REJECTED: input or corpus invalid
    VALIDATED --> DRAFTED: author returns a valid draft envelope
    DRAFTED --> CONTENT_CHECKED: deterministic checks complete
    CONTENT_CHECKED --> REVIEW_CHECKED: valid reviewer envelope
    REVIEW_CHECKED --> DRAFTED: blocked, repair unused and available
    REVIEW_CHECKED --> HOLD: blocked after repair or no repair
    REVIEW_CHECKED --> RENDERED: all checks pass, render and readback pass
    RENDERED --> PACKAGE_VERIFIED: verified package committed
    RENDERED --> PARTIAL: verified report committed, addendum unknown
    state "any working state" as ANY
    ANY --> HOLD: allowance exhausted
    ANY --> ERROR: adapter contract failure, exhausted retry, render or readback failure
    PACKAGE_VERIFIED --> [*]
    PARTIAL --> [*]
    HOLD --> [*]
    REJECTED --> [*]
    ERROR --> [*]
```

Source: [`architecture/states.mmd`](architecture/states.mmd).

## How a sentence is checked

Each factual block carries its text, one reference (source and fact ID) and the proposition it claims to state. The verifier parses the text with a closed grammar of four sentence forms, for example:

```text
The north branch catalogued 12 seed packets during March 2026 in the seed vault.
During March 2026, the north branch catalogued 12 seed packets in the seed vault.
The mobile cart catalogued no seed packets during February 2026 in the garden shed.
```

| Result | When |
|---|---|
| SUPPORTED | The text parses, matches its typed proposition and equals the cited fact, which is eligible for this document on the case date. |
| CONTRADICTED | Same subject, action, unit, period and scope as the cited eligible fact, but a different count or polarity. |
| UNKNOWN | The text does not parse under the closed grammar (extra clauses, adjectives, causes, two scopes, 0, 1,000, wrong plural). |
| INVALID | Structural or reference defects: no reference, unknown or ineligible fact, a fact about something else, non-ASCII text, a changed locked sentence or template, a repeated block. |
| NONFACTUAL_TEMPLATE | A heading or closing line that exactly equals a pinned template. |

Precedence is INVALID, then CONTRADICTED, then UNKNOWN. The verifier never searches the catalog for a better fact. Coverage is reported per required fact as the list of supporting block IDs; there is no score. Details: [docs/claim-checks.md](docs/claim-checks.md).

## Run it

```sh
python3 demo/run_demos.py /tmp/egdp-demo           # 15 demonstration checks on the built-in catalog
python3 -m unittest discover -s tests              # full test suite
python3 -m evidence_pipeline --workspace ROOT prepare CASE [--resume]
python3 -m evidence_pipeline --workspace ROOT inspect IDENTITY
python3 -m evidence_pipeline --workspace ROOT export IDENTITY TARGET
```

ROOT is a private directory (mode 0700) with `cases/CASE/` holding `case.json` and the selected corpus files. The pipeline creates `store.sqlite3`, `locks/` and `exports/` there. Exit codes: 0 verified package, verified inspect or local export; 2 REJECTED or ERROR; 3 HOLD or PARTIAL; 1 when the result cannot be recorded or reported; 64 usage error. The case format is in [docs/contract.md](docs/contract.md).

## Results (author's runs)

The suite has 214 tests. 132 of them run the rows of a file of literal expected outcomes that was fixed before the first implementation run. One of those rows was corrected afterwards. Fifty-four rows were added: one next to that correction, 29 for the two defects found in the first review and 24 for the defect found in the second. Each change is published with its reason in [`tests/oracle_errata.json`](tests/oracle_errata.json), and every added expectation was written before the fix it tests. The 15 demonstration checks pass and give byte-identical results on CPython 3.11, 3.12 and 3.13. Counts per interpreter, the real-process and injected checks, and what is not tested are in [docs/test-coverage.md](docs/test-coverage.md). A second AI provider reviewed each candidate archive up to v0.1.2; [docs/review-history.md](docs/review-history.md) lists its findings and the fixes.

## Limits worth knowing first

- Linux only. The pipeline refuses to run without `O_NOFOLLOW` and directory-descriptor support.
- The workspace is assumed private and cooperative. Nothing here defends against another process of the same user or an administrator.
- The audit hook that blocks network and process calls in the CLI is an in-process guard, not a sandbox.
- A noncooperating process that creates an empty directory at the export target between the final check and the rename can have that empty directory replaced (POSIX rename semantics). Non-empty targets are never overwritten.
- No guarantee across power loss. SQLite runs with `synchronous=FULL`, but the hardware is outside the test.

More in [docs/known-limitations.md](docs/known-limitations.md) and [docs/threat-model.md](docs/threat-model.md).

## Authorship

Direction, scope and review decisions: the author. Engineering specification and test requirements: a second AI provider. Implementation and test oracle: AI-assisted.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
