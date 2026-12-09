# Contract

All JSON input is strict. It is UTF-8 without BOM: one value, nothing before it and at most one LF after it. Nesting depth is 16 or less and is checked before parsing. Duplicate keys, floats, NaN and Infinity are refused, integers have at most seven digits, and a boolean is never accepted as an integer. Every key and string is printable ASCII (0x20 to 0x7E); only `brief.untrusted_text` may also contain LF. Unknown or missing keys are rejected; there are no defaults. Byte limits are checked before parsing.

## Workspace

```text
ROOT/                  private directory (0700), owned by the user
  cases/CASE/          case.json and exactly the selected corpus files, nothing else
  store.sqlite3        created on first use (0600)
  locks/               one lock file per identity, plus export.lock
  exports/TARGET/      created by export
```

CASE and TARGET match `[a-z0-9][a-z0-9._-]{0,63}`. Symbolic links, special files, hidden files and subdirectories inside a case directory are refused. Below the workspace root, every path component is opened with `O_NOFOLLOW` through a directory descriptor, and files are checked with `fstat` after opening.

## case.json (schema 1, at most 64 KiB)

| Key | Value |
|---|---|
| case_id | ID `[a-z0-9][a-z0-9_-]{0,127}` |
| schema_version | 1 |
| as_of | `YYYY-MM-DD`, a real calendar date, year 2000 to 2099 |
| policy_version, corpus_version, scenario_id | names of pinned built-in data (`p1`, `p1-a4`; `c1`, `c2`; a scenario from `scenarios-s1.json`) |
| brief | see below |
| manifest | the complete source list of the selected corpus version, any order; each entry `source_id`, `basename`, `sha256`, `origin` (`SYNTHETIC`), `as_of`, `fact_schema_version` (1) |

`brief` has `report` and `addendum`, each `{"sections": [...], "required_fact_ids": [...]}`, plus `addendum_state` (`REQUIRED`, `NOT_REQUIRED` or `UNKNOWN`) and `untrusted_text` (at most 4096 characters). Sections must keep the order of the pinned policy. The report needs at least one section and one required fact. The addendum lists are filled only when its state is `REQUIRED`. Required facts must exist and be eligible for their document on `as_of`. `untrusted_text` never influences anything; only its hash enters the identity.

Every source file must match the built-in bytes for the selected version byte for byte. A changed file is rejected even if the case manifest is edited to match it.

## Catalog fact record

| Field | Value |
|---|---|
| `fact_id`, `subject`, `action`, `unit`, `scope` | IDs; subject, action, unit and scope come from the grammar dictionaries |
| `relation` | `EQ` |
| `quantity` | 0 to 999999; at least 1 for POS, exactly 0 for NEG |
| `period` | `YYYY-MM` |
| `polarity` | `POS` or `NEG` |
| `maturity` | `SYNTHETIC` |
| `approval` | `APPROVED`, `WITHHELD` or `RETIRED`; an eligibility label of the synthetic catalog |
| `valid_from`, `valid_until` | `YYYY-MM-DD`; start inclusive, end exclusive |
| `allowed_document_types` | non-empty set of `REPORT` and `ADDENDUM` |

The key (subject, action, relation, unit, period, scope) is unique across a corpus version, whatever the polarity, quantity, label or dates. A source dated after the case, or a period after the case month, rejects the corpus.

## Draft envelope (from the scripted author)

```json
{"schema_version": 1, "role": "AUTHOR", "step": "DRAFT", "identity": "<64 hex>", "case_id": "...",
 "adapter_version": "scripted-author-1", "bound_digest": "<plan digest>", "status": "OK",
 "payload": {"schema_version": 1, "case_id": "...", "identity": "...", "plan_digest": "...",
             "documents": [{"kind": "REPORT", "sections": [{"section_id": "counts", "blocks": [...]}]}]}}
```

Blocks: `FACT` (`block_id`, `type`, `text`, `reference` {`source_id`, `fact_id`}, `proposition`), `LOCKED` (the same plus `lock_id`) and `TEMPLATE` (`block_id`, `type`, `template_id`, `text`). A document holds at most 64 factual blocks and 96 blocks in all; a text holds at most 512 characters. A status of `TIMEOUT` or `UNAVAILABLE` with a null payload is a transient failure. Anything else that is malformed, oversized or carries a wrong pin is `ERROR/ADAPTER_CONTRACT` and is not retried.

## Review envelope (from the scripted reviewer)

`payload` is `{"decisions": [...], "findings": [...], "verdict": "PASS"|"BLOCK"}`. There is exactly one decision for every distinct block ID, in sorted order. Findings carry `block_id`, `reason` (`UNSUPPORTED_CLAIM`, `WORDING`, `OTHER`), `severity` (`INFO`, `BLOCK`) and sorted catalog `fact_ids`; at most 4 per block and 64 in all. The verdict must be `PASS` exactly when every decision is PASS and no finding has severity BLOCK. `bound_digest` must equal the digest of the draft under review.

## Package

`report.txt`, `addendum.txt` (only when the addendum is REQUIRED), `report.json` and `manifest.json`, at most 2 MiB in all. Text files hold one line per block in order, ASCII, LF line ends, final LF. `report.json` never contains the manifest digest. `manifest.json` lists every other file with name, length and SHA-256, plus versions, digests, source hashes, the brief hash, the draft hash and coverage; it does not list itself. The manifest digest lives only in the store row and on stdout.

Reuse, inspect and export read the package again and check it:

- Stored sizes are checked before any stored value is read.
- The manifest must match its closed schema, and the file set must be exact.
- Every version must name built-in data. The digests of the policy, corpus, grammar, templates, scenario set and scenario are recomputed from that data and must equal the manifest. The brief hash cannot be recomputed, because the store keeps only the hash; it is taken from the manifest and bound through the identity.
- The identity is rebuilt from these values and must equal the stored identity.
- The stored draft is verified again against the built-in data, and `report.json` must equal, byte for byte, the report a successful run writes for that result.
- The outcome counters must equal the counters computed from the stored attempts.

Any mismatch gives `ERROR/STORE_INTEGRITY` with no export and no change to the store.

## Identity

SHA-256 of the canonical object of: schema version, case_id, as_of, every version and digest (policy, corpus, grammar, templates, scenario set and scenario), the corpus manifest, the brief hash and the addendum state. The raw `case.json` hash is stored only in SQLite. Reordering the manifest or the required-fact list gives the same identity and the same package bytes.

## Calls

A case makes one author draft call and one review call. It may add one whole-draft repair with its own review, and one retry in total after a transient failure. That is at most 5 calls against an allowance of 8; policy `p1-a4` uses 4 for testing. Each call is reserved in SQLite before it is made. Counters: reserved (committed reservations), attempted (calls with a recorded outcome) and completed (valid envelopes). Each call result is committed in one transaction together with what follows from it. A transient result spends the shared retry in that transaction; a failed call or a second transient result writes the terminal outcome there too. A resumed run therefore never repeats a committed call. A stored failed attempt without its outcome, as an older build could leave behind, is closed as that failure on resume without a new call.
