---
type: is
id: is-01ma7n9ngj0ybgbn5rb8jw0ksa
title: "metaproc: follow-up PR adopting strif>=4.0.0, replacing io/mkdir_lock.py with a strif.mkdir_lock shim (metaproc bead mp-mkdt)"
kind: task
status: in_progress
priority: 1
version: 7
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
child_order_hints:
  - is-01ma8545dxq9c8kg0k4q53r15p
  - is-01ma85469y37103pr3cw1f49g7
hold: null
hold_until: null
created_at: 2026-12-19T17:23:51.442Z
updated_at: 2026-12-19T22:00:59.172Z
started_at: 2026-12-19T21:34:11.116Z
---
Follow-up PR on jlevy/metaproc (its bead: mp-mkdt), opened after Stack #139 merges and strif v4.0.0 is on PyPI. Do not fold it into the stack.

Prototype evidence (scratch worktree at 42b507d, strif@43fa7b4 swapped into the venv, src/metaproc/io/mkdir_lock.py replaced by a 54-line re-export shim): full suite 6288 passed, 37 failed, 17 skipped, against a baseline of 6325 passed. All 37 failures are tests of the deleted internals or hand-written old-schema `owner.json` fixtures: 31 in tests/test_mkdir_lock.py, 4 in tests/test_orchestrator_lease.py, 1 in tests/test_claimed_items.py, 1 in tests/test_slot_coordinator_vehicle_b_safe_mode.py. None of the 7 callers needed a code change.

Change list:
- pyproject.toml: `strif>=3.1.0` to `strif>=4.0.0`; relock uv.lock (kpress, metabrowser, softschema and prettyfmt carry no `<4` cap).
- uv.toml `[exclude-newer-package]`: add a `strif` timestamp, since 4.0.0 will be inside the 14-day cool-off. SUPPLY-CHAIN-SECURITY.md "Audited First-Party Exceptions": add an audited `strif==4.0.0` entry reviewed against 3.1.0 and change "Seven" to "Eight". This needs the owner's explicit exemption; the alternative is to wait 14 days after upload.
- src/metaproc/io/mkdir_lock.py (2,136 lines): replace with a shim that re-exports `strif.mkdir_lock` under metaproc's names (`MkdirLockLease`/`DirLock` = `MkdirLock`, `MkdirLockTimeoutError` = `LockTimeoutError`, `DEFAULT_TIMEOUT_S`, `DEFAULT_POLL_INTERVAL_S`, `QUARANTINE_RETENTION_S`, `OWNER_FILE_NAME` = `LOCK_INFO_FILE_NAME`). Use `from strif.mkdir_lock import ...`; `import strif.mkdir_lock as m` binds the function.
- Keep: src/metaproc/runpool/host_admission.py, src/metaproc/io/_lock_fs.py, src/metaproc/io/orchestrator_lease.py, src/metaproc/io/process_liveness.py. A mutex does not cover the counted slot semaphore, `lease.json` with `record_child`, the heartbeat lease, or psutil liveness.
- Decide the teardown policy at the 6 `with mkdir_lock(...)` sites (credential_pool.py x2, overrides.py x2, claimed_items.py, gemini_cli.py): strif raises a release `OSError` after a normal body exit; metaproc's copy logged it at debug and continued.
- tests/test_mkdir_lock.py (2,872 lines): cut to a small contract test of the shim. Rewrite the 6 old-schema fixtures as format-agnostic crashed-holder fixtures (a subprocess acquires, then `os._exit`). Check the tests/test_locking_policy.py allowlist.
- Shipped docs: src/metaproc/docs/arch-file-io-utilities.md (lines 114 and 130-138) and src/metaproc/docs/arch-runpool.md (lines 490-491): `owner.json` to `lock_info.json`, and link https://github.com/jlevy/strif/blob/v4.0.0/docs/mkdir-lock-reference.md by absolute URL.
- Gate: `make verify`.

Net effect: about 4,800 lines leave metaproc.

Cost per uncontended `with mkdir_lock` cycle, measured on local ext4 (median): main 0.09 ms, #138 0.60 ms, strif 1.03 ms in an empty parent directory. With 10,000 sibling entries in the parent: main 0.08 ms, #138 9.6 ms, strif 0.93 ms. So in metaproc's small lock directories strif is somewhat slower than #138's copy, and it does not grow with directory size. Syscalls per cycle (strace): about 120 for strif, 123 for #138, 4 on main; on NFS or Filestore each metadata call is a round trip.

## Notes

User decision 2026-12-19 (verbatim): 'yes all jlevy packages are exempt as they are first party'. Depend on strif==4.0.0rc1 end to end first (prerelease allowed for strif), via a package-scoped uv.toml [exclude-newer-package] strif entry plus an 'Audited First-Party Exceptions' entry in SUPPLY-CHAIN-SECURITY.md, following the existing softschema/frontmatter-format pattern; then move to strif>=4.0.0 after the final tag.

2026-12-19: Draft PR jlevy/metaproc#141 (branch feat/adopt-strif-mkdir-lock, base refactor/simplify-mkdir-lock-and-admission = #138 at b6aad2fd), head 32d2ed7c. Commits: 3e8aa8f8 (temporary strif git pin @4c49134, strif>=4.0.0rc1), a26e95ae (delete io/mkdir_lock.py, direct strif imports at 7 call sites, contract test, crashed-holder fixtures), a09dbbe9 (docs, CHANGELOG, SUPPLY-CHAIN strif==4.0.0rc1 exception), 32d2ed7c (help registry word count + skill). 432 added / 5,270 removed. Local: 6408 passed/17 skipped at b6aad2fd and with only the pin; 6371 passed/16 skipped at 32d2ed7c; lint-check, flowmark, links, doc dates, hygiene, supply chain pass; uv build + wheel/sdist inspection pass; smoke install fails until rc1 is on PyPI (expected). Not formally in Stack #139 (REST could not add it): strif-wcoy. rc1 switch checklist: strif-559n. uv.toml strif entry deferred to the switch, since exclude-newer does not apply to a git source.
