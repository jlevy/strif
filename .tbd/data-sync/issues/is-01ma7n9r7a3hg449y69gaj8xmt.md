---
type: is
id: is-01ma7n9r7a3hg449y69gaj8xmt
title: "metaproc swap PR: refresh run-ID doc examples for the 6-digit timestamp fraction in strif>=3.2"
kind: task
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:54.218Z
updated_at: 2026-12-19T17:23:54.218Z
---
Rides the strif bump in the metaproc swap PR; independent of locking.

strif 3.2.0 changed `new_timestamped_uid()` from a 10-digit to a 6-digit fraction. Measured: strif 3.1.0 gives `20261219T171125Z-3819170000-g76z460`; strif@43fa7b4 gives `20261219T171125Z-459641-2cw7l7d`, and metaproc then generates `run-20261219T171125Z.459702.zwqorqvcju`.

metaproc's ID patterns use `\d+`, and the full suite passes with strif@43fa7b4, so nothing breaks. The shipped examples go stale: src/metaproc/docs/conventions.md:69 and :325 show 10-digit fractions. Test literals with 10 digits (tests/test_ids.py, tests/test_gcp_commands.py, tests/test_run_id.py, tests/fixtures/operations_summary_v1/) stay valid as old-format samples.

Update the two doc examples and add one sentence that both widths are valid. `file_mtime_hash` also changed its key in 3.2.0; metaproc uses it only for the in-memory MtimeCache, so no persisted keys are affected.
