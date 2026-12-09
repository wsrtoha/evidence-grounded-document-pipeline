# Known limitations

1. Synthetic scope. The catalog, scenarios and documents are invented. Results describe conformity to that catalog only.
2. Linux only. The pipeline needs `O_NOFOLLOW`, `O_DIRECTORY` and directory-descriptor support and stops with `ERROR/UNSUPPORTED_PLATFORM` otherwise. CI and author runs use Linux.
3. Cooperative workspace. Locks, SQLite transactions and path checks assume one user owns the workspace and no other process of that user attacks it. SQLite opens the database and its journal by path name inside the verified directory; a same-user race on those paths is not defended.
4. Export race. Export refuses any existing target, empty or not, and checks again just before the rename. POSIX `rename` still replaces an empty directory that a noncooperating process creates in the gap. A non-empty target is never replaced.
5. Durability. Files and directories are flushed with `fsync`, and SQLite uses `synchronous=FULL`. That is not a guarantee across power loss or faulty storage. If the final directory flush after an export fails, the result is `ERROR/EXPORT_DURABILITY_UNCERTAIN` and the exported files stay in place.
6. Guard. The CLI audit hook blocks network and process calls in its own process. It is not a sandbox. The test run without network as an unprivileged user is a separate check.
7. Package size bound. Valid inputs cannot reach the 2 MiB package limit, so that bound is tested with a lower injected limit.
8. Integrity. Store checks detect changed, missing or extra rows and files, a manifest outside its schema or pins, and oversized stored values. They do not detect a coordinated rewrite of every record and hash by someone with write access to the store. The store keeps only a hash of the brief. The list of required facts is therefore checked against the brief when a run starts, not when a stored package is read again.
9. Grammar. Four fixed sentence forms and small dictionaries. Anything else is UNKNOWN by design.
