---
type: is
id: is-01maagq0g41pppnatgh6me9zd9
title: Fix Windows PermissionError acquire loop, NFS operator-release tombstone retention, ACL false denials, and minor bugs
kind: bug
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
created_at: 2026-12-20T20:01:29.091Z
updated_at: 2026-12-20T20:02:09.060Z
started_at: 2026-12-20T20:02:09.060Z
---
Fix concrete correctness bugs in src/strif/mkdir_locking.py @ 1e8555e3: (1) Windows PermissionError acquire loop (L3119-3162): do not trap os.rename(stage_dir, path) in _retry_win_permission(..., deadline=deadline); inspect lock_path immediately on Windows PermissionError so contended locks enter dead-owner reclaim and NotADirectoryError fires immediately, and reset rename_attempted=False before raising LockTimeoutError so no bogus add_note is attached. (2) NFS acdirmin dentry-cache ABA race (_release_mkdir_lock L3570-3588): retain stale-<token> on operator release_mkdir_lock() (expected_dev is None) just like _quarantine_dead_lock() so concurrent multi-host operators/reclaimers collide atomically for retention_s (300s >> acdirmax=60s), while keeping live self-release (MkdirLock.release()) immediate and zero-clutter. (3) POSIX/NFSv4 ACL false PermissionError (_locktmp_shuts_out_holder L2715-2738): do not reject .locktmp/ from Unix st_mode bits when POSIX/NFSv4 ACL xattrs are present. (4) Stop _timeout_err() (L3062) from calling _probe_fs_now() (disk write on timeout=0 try-lock); set argtypes/restype on macOS libc.gethostuuid (L298-325); fix Mkmkdir_locking() typo at tests/test_mkdir_locking.py:4525; align MkdirLock.release() docstring with _released behavior on False.
