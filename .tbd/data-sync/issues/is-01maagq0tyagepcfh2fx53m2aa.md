---
type: is
id: is-01maagq0tyagepcfh2fx53m2aa
title: Make fsync opt-in (fsync=False default) and trim strif top-level exports
kind: task
status: in_progress
priority: 1
version: 5
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq15hw1mqtemb1br9qsd2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:01:29.437Z
updated_at: 2026-12-20T22:15:01.826Z
started_at: 2026-12-20T20:02:09.070Z
---
Layer 3: Add fsync: bool = False to mkdir_lock() and acquire_mkdir_lock() (matching strif.atomic_write_text(), preserving opt-in fsync=True). Promote _LockHolderState to public LockHolderState. Trim top-level strif.__all__ to the 7 core runtime symbols (mkdir_lock, acquire_mkdir_lock, release_mkdir_lock, MkdirLock, LockTimeoutError, LockLostError, LockHolderState); keep protocol constants (LOCK_OWNER_FILE_PREFIX='owner-', LOCK_FORMAT_VERSION, DEFAULT_LOCK_TIMEOUT_S, DEFAULT_LOCK_POLL_INTERVAL_S) on strif.mkdir_locking.__all__ (replacing LOCK_INFO_FILE_NAME).

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 599afcc4, 11/11 CI green in run 50686734632, independently Approved with 0 findings remaining). Ready for Astra/human review; close on merge.
