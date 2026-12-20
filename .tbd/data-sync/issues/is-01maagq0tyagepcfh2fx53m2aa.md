---
type: is
id: is-01maagq0tyagepcfh2fx53m2aa
title: Make fsync opt-in (fsync=False default) and trim strif top-level exports
kind: task
status: in_progress
priority: 1
version: 3
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq15hw1mqtemb1br9qsd2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:01:29.437Z
updated_at: 2026-12-20T20:02:09.070Z
started_at: 2026-12-20T20:02:09.070Z
---
Add fsync: bool = False to mkdir_lock() and acquire_mkdir_lock() (aligning with strif.atomic_write_text(), avoiding 2 disk flushes on every uncontended acquire and on contended timeout=0 try-locks, while preserving fsync=True for callers needing post-power-loss reboot durability on delayed-allocation filesystems). Export public LockHolderState (replacing private _LockHolderState on LockTimeoutError.holder_state). Trim strif.__all__ top-level exports to the core locking API (mkdir_lock, acquire_mkdir_lock, release_mkdir_lock, MkdirLock, LockTimeoutError, LockLostError, LockHolderState, LOCK_INFO_FILE_NAME), leaving DEFAULT_LOCK_TIMEOUT_S, DEFAULT_LOCK_POLL_INTERVAL_S, and LOCK_FORMAT_VERSION on strif.mkdir_locking.
