# Demonstration results

Synthetic seed-library catalog only. 15 of 15 checks PASS.

| Demo | Expected | Actual | Calls (reserved/attempted/completed) | Check |
|---|---|---|---|---|
| verified-report | PACKAGE_VERIFIED / VERIFIED | PACKAGE_VERIFIED / VERIFIED | 2/2/2 | PASS |
| verified-report-and-addendum | PACKAGE_VERIFIED / VERIFIED | PACKAGE_VERIFIED / VERIFIED | 2/2/2 | PASS |
| equivalent-sentence-order | PACKAGE_VERIFIED / VERIFIED | PACKAGE_VERIFIED / VERIFIED | 2/2/2 | PASS |
| locked-sentence-and-one-repair | PACKAGE_VERIFIED / VERIFIED | PACKAGE_VERIFIED / VERIFIED | 4/4/4 | PASS |
| one-transient-retry | PACKAGE_VERIFIED / VERIFIED | PACKAGE_VERIFIED / VERIFIED | 3/3/2 | PASS |
| addendum-requirement-unknown | PARTIAL / ADDENDUM_UNKNOWN | PARTIAL / ADDENDUM_UNKNOWN | 2/2/2 | PASS |
| contradicted-count-on-required-fact | HOLD / COVERAGE_GAP | HOLD / COVERAGE_GAP | 2/2/2 | PASS |
| ineligible-citations | HOLD / CONTENT_BLOCK | HOLD / CONTENT_BLOCK | 2/2/2 | PASS |
| reviewer-block | HOLD / REVIEW_BLOCK | HOLD / REVIEW_BLOCK | 2/2/2 | PASS |
| unparsed-sentences | HOLD / CONTENT_BLOCK | HOLD / CONTENT_BLOCK | 2/2/2 | PASS |
| malformed-author-output | ERROR / ADAPTER_CONTRACT | ERROR / ADAPTER_CONTRACT | 1/1/0 | PASS |
| untrusted-brief-text-ignored | PACKAGE_VERIFIED / VERIFIED | PACKAGE_VERIFIED / VERIFIED | 2/2/2 | PASS |
| reuse-without-calls | PACKAGE_VERIFIED / 0 | PACKAGE_VERIFIED / 0 | - | PASS |
| local-export | EXPORTED / ['manifest.json', 'report.json', 'report.txt'] | EXPORTED / ['manifest.json', 'report.json', 'report.txt'] | - | PASS |
| partial-not-exportable | ERROR / NOT_EXPORTABLE | ERROR / NOT_EXPORTABLE | - | PASS |

Sample exported report.txt:

```text
Seed Library Inventory Bulletin
The north branch catalogued 12 seed packets during March 2026 in the seed vault.
Counts refer to the synthetic catalog only.
```
