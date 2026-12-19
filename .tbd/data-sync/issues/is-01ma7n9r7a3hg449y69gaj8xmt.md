---
type: is
id: is-01ma7n9r7a3hg449y69gaj8xmt
title: "metaproc swap PR: refresh run-ID doc examples for the 6-digit timestamp fraction in strif>=3.2"
kind: task
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:54.218Z
updated_at: 2026-12-19T22:00:37.204Z
closed_at: 2026-12-19T22:00:37.204Z
close_reason: "Delivered in jlevy/metaproc#141 (draft, branch feat/adopt-strif-mkdir-lock) at 32d2ed7c: src/metaproc/docs/arch-file-io-utilities.md has a new Directory Locks section (non-rolling v0.7.0 cutover with both measured mixed-fleet failure modes, self-healing empty v0.7.0 dirs, fail-closed handling of other content, token-bound release_mkdir_lock recovery for an unprovable owner), CHANGELOG Changed entry (incl. development-build debris: owner.json, .owner/, .<name>.stage-/stale-/clean-/guard- siblings), arch-runpool.md and arch-authentication.md name strif's lock and lock_info.json, and conventions.md run-ID examples use the 6-digit fraction with a sentence that 10-digit IDs stay valid. Contract tests pin the cutover claims (tests/test_mkdir_lock.py)."
resolution: null
duplicate_of: null
---
Rides the strif bump in the metaproc swap PR; independent of locking.

strif 3.2.0 changed `new_timestamped_uid()` from a 10-digit to a 6-digit fraction. Measured: strif 3.1.0 gives `20261219T171125Z-3819170000-g76z460`; strif@43fa7b4 gives `20261219T171125Z-459641-2cw7l7d`, and metaproc then generates `run-20261219T171125Z.459702.zwqorqvcju`.

metaproc's ID patterns use `\d+`, and the full suite passes with strif@43fa7b4, so nothing breaks. The shipped examples go stale: src/metaproc/docs/conventions.md:69 and :325 show 10-digit fractions. Test literals with 10 digits (tests/test_ids.py, tests/test_gcp_commands.py, tests/test_run_id.py, tests/fixtures/operations_summary_v1/) stay valid as old-format samples.

Update the two doc examples and add one sentence that both widths are valid. `file_mtime_hash` also changed its key in 3.2.0; metaproc uses it only for the in-memory MtimeCache, so no persisted keys are affected.
