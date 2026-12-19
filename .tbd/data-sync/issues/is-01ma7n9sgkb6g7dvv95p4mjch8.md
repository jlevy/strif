---
type: is
id: is-01ma7n9sgkb6g7dvv95p4mjch8
title: "strif PR #17: export LOCK_FORMAT_VERSION and LOCK_QUARANTINE_RETENTION_S from the package, or drop them from mkdir_lock.__all__"
kind: task
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
hold: null
hold_until: null
created_at: 2026-12-19T17:23:55.539Z
updated_at: 2026-12-19T20:01:57.262Z
started_at: 2026-12-19T20:01:48.218Z
closed_at: 2026-12-19T20:01:57.262Z
close_reason: "Fixed in PR #17 (commits 251bd00, b8491a9, ec48dde; head df4b92e, CI 11/11 green); strif-q0di item 8 deferred to strif-4nn1. Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780596"
resolution: null
duplicate_of: null
---
Target: jlevy/strif PR #17. Line references are at 43fa7b4.

src/strif/mkdir_lock.py:90-101 lists `LOCK_QUARANTINE_RETENTION_S` (line 93) and `LOCK_FORMAT_VERSION` (line 95) in `__all__`. src/strif/__init__.py imports 8 lock names (lines 4-13) and exports them (lines 58-66); those two are missing. Measured: `hasattr(strif, "LOCK_FORMAT_VERSION")` and `hasattr(strif, "LOCK_QUARANTINE_RETENTION_S")` are both False.

strif's AGENTS.md requires every public symbol in both the submodule `__all__` and src/strif/__init__.py.

metaproc's shim re-exports the retention constant as `QUARANTINE_RETENTION_S`, and a format constant is what a downstream contract test or migration check would assert on. Either add both to src/strif/__init__.py (import block and `__all__`) or drop them from the submodule `__all__`. Adding them later is additive, so this does not block the tag.
