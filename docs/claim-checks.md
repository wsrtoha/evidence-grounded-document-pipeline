# Claim checks

## Grammar

The grammar is closed. It has four forms and small dictionaries in `evidence_pipeline/data/grammar-g1.json`.

| Form | Pattern |
|---|---|
| P1 | `<Subject> <action> <count> <unit> during <Month> <YYYY> in <scope>.` |
| P2 | `During <Month> <YYYY>, <subject> <action> <count> <unit> in <scope>.` |
| N1 | `<Subject> <action> no <plural unit> during <Month> <YYYY> in <scope>.` |
| N2 | `During <Month> <YYYY>, <subject> <action> no <plural unit> in <scope>.` |

- Count: 1 to 999999, plain decimal, no leading zero and no separators. Count 1 takes the singular unit; 2 and above take the plural.
- Negative forms have no count and mean quantity 0 with polarity NEG.
- Months are English month names. Years run from 2000 to 2099, the same closed range used for every date in the case and the catalog.
- Spacing, capitals and the final full stop are exact.

**Why every sentence has at most one reading.** The slots are separated by fixed delimiters: a space, `during`, `in`, `, ` and the final full stop. Every dictionary entry is lowercase letters and spaces. It contains none of the reserved words (`during`, `in`, `no` and the month names) and appears only once across all dictionaries. P1 and N1 start with a capitalized subject, P2 and N2 start with `During`, so the first word decides between the two pairs. Inside a pair, a digit decides P versus N. Count and year are digit strings and cannot appear inside a dictionary entry. So once the form is fixed, each slot boundary is fixed, and each slot can hold only one dictionary entry.

**What the tests cover.** Tests back the argument above:

- every tuple of subject, action, unit and scope is formatted in all four forms, with counts 1, 2 and 999999 for the positive forms. Each of the 432 sentences is distinct and parses back to exactly its tuple, with exactly one reading;
- every count from 1 to 999999 round-trips in one fixed form;
- every one of the 1200 months from January 2000 to December 2099 round-trips in all four forms;
- dictionaries with a reserved word, a repeated entry or a capital letter are refused when the grammar loads.

The tests do not enumerate the full product of counts, months and dictionary tuples (about 130 billion sentences). The argument above covers that product.

The renderer writes each sentence exactly as it was verified, in the canonical or an equivalent form. It never rewrites a sentence.

## Status per block

All applicable checks run, the reason codes are sorted, and the status follows the precedence INVALID > CONTRADICTED > UNKNOWN > SUPPORTED.

| Condition | Status | Reason |
|---|---|---|
| Wrong block shape, reference object or proposition object | INVALID | BLOCK_SCHEMA |
| No reference | INVALID | REF_REQUIRED |
| Non-ASCII or control character in text | INVALID | TEXT_INVALID (grammar not run) |
| Repeated block ID (later occurrence) | INVALID | DUPLICATE_BLOCK_ID |
| Unknown source or fact | INVALID | REF_NOT_FOUND |
| Cited fact withheld, retired, outside its validity window or not allowed for this document kind | INVALID | REF_INELIGIBLE_WITHHELD, _RETIRED, _DATE, _KIND |
| Parsed subject, action, unit, period or scope differs from the cited fact | INVALID | REF_KEY_MISMATCH |
| Parsed text differs from the block's typed proposition | INVALID | PROPOSITION_MISMATCH |
| Locked block differs from its pinned entry; same lock used twice | INVALID | LOCK_TAMPER, DUPLICATE_LOCK |
| Template text differs from the pinned template | INVALID | TEMPLATE_MISMATCH |
| Same parsed proposition twice in one document (later block) | INVALID | DUPLICATE_PROPOSITION |
| Same key as an eligible cited fact, different count or polarity | CONTRADICTED | FACT_VALUE_MISMATCH |
| Printable text outside the grammar | UNKNOWN | GRAMMAR_NO_MATCH |
| Text, typed proposition and eligible fact all agree | SUPPORTED | MATCH |
| Exact pinned template | NONFACTUAL_TEMPLATE | TEMPLATE_MATCH |

A locked block is one pinned sentence with a pinned reference. It is checked on every run like any other factual block. If its fact is retired in the selected catalog version, the block is INVALID; it is never exempt.

## Case outcome

Per document: `blocks_total = supported + contradicted + unknown + invalid + nonfactual_template`. Unparsed text counts as unknown. Each required fact maps to the sorted IDs of the SUPPORTED blocks that cite it; an empty list is a gap.

After the last allowed repair, a blocked case gets the first HOLD reason that applies, in this order: NO_FACTS (a document with no factual block), COVERAGE_GAP, CONTENT_BLOCK (any block not SUPPORTED or NONFACTUAL_TEMPLATE) and REVIEW_BLOCK (a valid reviewer BLOCK). A deterministic failure blocks the case even when the reviewer says PASS, and a reviewer BLOCK blocks it even when every block is SUPPORTED.
