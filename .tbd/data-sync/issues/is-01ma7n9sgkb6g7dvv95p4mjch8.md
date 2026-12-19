---
type: is
id: is-01ma7n9sgkb6g7dvv95p4mjch8
title: "strif PR #17: export LOCK_FORMAT_VERSION and LOCK_QUARANTINE_RETENTION_S from the package, or drop them from mkdir_lock.__all__"
kind: task
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:55.539Z
updated_at: 2026-12-19T17:23:55.539Z
---
Target: jlevy/strif PR #17. Line references are at 43fa7b4.

src/strif/mkdir_lock.py:90-101 lists `LOCK_QUARANTINE_RETENTION_S` (line 93) and `LOCK_FORMAT_VERSION` (line 95) in `__all__`. src/strif/__init__.py imports 8 lock names (lines 4-13) and exports them (lines 58-66); those two are missing. Measured: `hasattr(strif, "LOCK_FORMAT_VERSION")` and `hasattr(strif, "LOCK_QUARANTINE_RETENTION_S")` are both False.

strif's AGENTS.md requires every public symbol in both the submodule `__all__` and src/strif/__init__.py.

metaproc's shim re-exports the retention constant as `QUARANTINE_RETENTION_S`, and a format constant is what a downstream contract test or migration check would assert on. Either add both to src/strif/__init__.py (import block and `__all__`) or drop them from the submodule `__all__`. Adding them later is additive, so this does not block the tag.
