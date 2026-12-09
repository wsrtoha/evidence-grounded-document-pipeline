# Review history

## v0.1.2 license successor

A second AI provider reviewed the exact v0.1.2 archive and found no further blocking defect. This successor adds the Apache-2.0 `LICENSE` file and changes text only. The text changes cover the license and authorship sections of the README, the tense of the review statements, precision fixes in these documents and a wording pass over comments and docstrings. Program behavior, test expectations, data and demonstration results are unchanged.

## v0.1.2 (rework after the second review)

A second AI provider reviewed the exact v0.1.1 archive. It confirmed that F-01 and F-02 were closed and found one more blocking defect. The defect was reproduced on the unchanged v0.1.1 code with the reviewer's own script; the output matched the reviewer's log byte for byte. Rows case-163 to case-186 in `tests/oracle_errata.json` hold the literal expectations, written before the fix; 17 of the 24 new rows failed on v0.1.1.

1. **F-03: the package check did not validate the stored report below the top level.** A block with the status `INVALID_STATUS` and an extra field, with every local length, hash and record digest updated, still passed reuse, inspect and export. The same gap applied to the stored draft (an extra key, a changed plan digest) and to the outcome counters. The check now verifies the stored draft again against the built-in corpus, grammar, templates and policy. The plan is rebuilt from the manifest and must match the draft's own plan digest. It then rebuilds the report a successful run writes and requires the stored `report.json` to match it byte for byte. Every nested key, type, status, reason, count and coverage entry is covered this way. The outcome counters must equal those computed from the stored attempts, and the repair flag must match the stored repair attempt. Rows case-163 to case-184 each change one or more fields; none of them exports, makes a call or changes the store. Rows case-185 and case-186 show that valid packages with a repair or an addendum still pass.

The F-01 and F-02 rows still pass unchanged.

## v0.1.1 (rework after the first review)

A second AI provider reviewed the exact v0.1.0 archive and found two blocking defects. Both were reproduced on the unchanged v0.1.0 code with the reviewer's own script before any fix. Rows case-134 to case-161 in `tests/oracle_errata.json` hold their literal expectations, written before the fix; 24 of the 29 new rows failed on v0.1.0.

1. **F-01: a transient result and the spending of the retry were two transactions.** An interruption between them left a stored transient attempt with the retry still unspent. Resume then made a third call and ended as `ERROR/ADAPTER_CONTRACT` instead of `ERROR/ADAPTER_TRANSIENT_EXHAUSTED`. The same split let a resumed run repeat a call whose failure was stored before its outcome. Each call result is now committed in one transaction together with the retry or the terminal outcome. The retry counts as spent once any transient or consumed attempt exists. On resume, a stored failure without its outcome is closed as that failure with no new call. Rows: case-134 to case-140. They use injected interruptions and hand-written stored states, not a real SIGKILL; the SIGKILL row case-063 is unchanged.
2. **F-02: reuse, inspect and export did not check the whole manifest.** A manifest with `schema_version` 999, an unknown policy and an extra field, with its own length and hash updated, was still exported. The package check now enforces closed manifest and report schemas and recomputes every pin from the built-in data. It rebuilds the identity and requires the exact file set. It checks the report against the manifest, the outcome record and the stored draft, and it bounds stored sizes before reading them. Rows: case-141 to case-161; tests: `test_f02_size_boundaries`, `test_f02_row_count_boundary`, `test_f02_declared_length_must_equal_stored_length`. A coordinated rewrite of every record and hash is still out of scope.

The reviewer accepted the case-126 correction and case-133. Row case-162 checks the export with a short-progress writer directly. The command returns `EXPORTED` with exit 0 and the exact files. No temporary directory is left, and the stored package is unchanged.

## v0.1.0 (first candidate)

No external review yet at delivery. A second AI provider then reviewed this archive; its findings are listed under v0.1.1.

### Found by the author before delivery

Each defect was reproduced on a reconstruction of the code before the fix: all five regression tests fail there and pass here.

1. **R-1: an unexpected exception inside an adapter call escaped as a traceback.** The call is now recorded as attempted and the case ends as `ERROR/ADAPTER_CONTRACT`. Test: `test_r1_unexpected_adapter_exception_is_a_contract_error`.
2. **R-2: every SQLite error was reported as contention.** Only "locked" or "busy" now gives the invocation result `HOLD/STORE_BUSY`; other database errors give `ERROR/STORE_IO`. Test: `test_r2_only_contention_maps_to_store_busy`.
3. **R-3: an oversized file found during export readback skipped the cleanup.** The size error now goes through the same cleanup as any other export I/O failure, so no temporary directory is left. Test: `test_r3_oversized_export_readback_cleans_up`.
4. **R-4: two exports of the same package from one process used the same temporary directory name.** The name now carries a random suffix. Test: `test_r4_temp_directory_names_do_not_collide`.
5. **R-5: an unexpected failure in the CLI ended with a traceback.** The CLI now prints `ERROR/INTERNAL_ERROR` as JSON and exits with 2. Test: `test_r5_cli_reports_unexpected_failures_without_traceback`.

### Expected-outcome correction

One row of the expected-outcome file was wrong (a depth case whose input exceeded the size bound). See [test-coverage.md](test-coverage.md) and `tests/oracle_errata.json`.
