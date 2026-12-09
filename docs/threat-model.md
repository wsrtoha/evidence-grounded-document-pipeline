# Threat model

## Trusted

- The installed package and its pinned data. Every data file is checked against a digest in `evidence_pipeline/registry.py` before use.
- The private workspace and the cooperating processes of this pipeline. They serialize through SQLite transactions and Linux `flock` locks.

## Untrusted

- `case.json`, including the brief and its free text.
- Every adapter envelope. The scripted adapters are built in, but their output is parsed and checked as if it came from outside.

## What the code defends against

| Threat | Control |
|---|---|
| Oversized, deeply nested or malformed JSON | Byte limit before parsing, depth prescan, strict loader, fixed reason codes |
| Text that looks like an instruction | `untrusted_text` is never read for meaning; only its hash enters the identity |
| Look-alike characters and invisible controls | Printable ASCII only; non-ASCII claim text is INVALID before the grammar runs |
| A fact that the case itself declares eligible | Catalog bytes must equal the pinned built-in bytes; the case cannot add or edit facts |
| A citation that does not speak to the sentence | Parsed key must equal the cited fact's key |
| A reviewer that passes a bad draft | Deterministic checks block on their own |
| A reviewer envelope for another draft or with gaps | Bound digest and an exact decision set are required |
| Retry storms | One transient retry per identity, reservations committed before calls, allowance per policy |
| Renderer drift | Independent readback compares exact bytes with the verified draft |
| Path tricks | `O_NOFOLLOW` per component, directory descriptors, `fstat` after open, special files refused |
| Overwriting results | Immutable store rows (SQLite triggers); export refuses any existing target |
| Network or process calls from the CLI | Audit hook denies socket connect, bind and lookup, subprocess, `os.system`, exec, spawn and fork |

## Out of scope

- Hostile processes of the same user, an administrator, or a compromised Python installation.
- OS-level isolation. The audit hook is an in-process guard and can be bypassed by code running in the same process.
- Network filesystems and power loss.
- The truth of anything outside the synthetic catalog.
