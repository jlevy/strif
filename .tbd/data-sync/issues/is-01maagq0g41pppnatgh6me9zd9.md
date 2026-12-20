---
type: is
id: is-01maagq0g41pppnatgh6me9zd9
title: Fix Windows PermissionError acquire loop, NFS operator-release tombstone retention, ACL false denials, and minor bugs
kind: bug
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
created_at: 2026-12-20T20:01:29.091Z
updated_at: 2026-12-20T22:15:01.570Z
started_at: 2026-12-20T20:02:09.060Z
---
Layer 3: Fix all orthogonal correctness findings from Astra Review P (P1, P3, P4, P6, P8, P9) and Audit A: (P1) rotate module-level _fork_generation token in os.register_at_fork(after_in_child=...) and check it on MkdirLock so PID-1 children in nested PID namespaces cannot release live parent's lock; (P3) reject trailing '.'/' ' and Windows DOS reserved names (CON/PRN/AUX/NUL/COM1-9/LPT1-9) cross-platform in _is_valid_lock_name(); (P4) remove _finish()'s duplicate swallow-and-disarm try/except so rename_attempted=True stays armed through return into the single bounded reconciliation + add_note() path; (P6) in _fsync_dir_if_supported() (when fsync=True), propagate EIO/ESTALE/EACCES/EMFILE and suppress only unsupported-op errnos (EINVAL, ENOTSUP, EOPNOTSUPP, ENOSYS, EISDIR); (P8) add per-handle threading.RLock + _released/_released_by_handle + _release_for_context_exit() so early or signal-handler release never triggers spurious LockLostError on with-block exit; (P9) remove source-word bans ('metaproc'/'psutil' & _liveness.py checks) in tests/test_mkdir_locking.py:155-180 and clarify contention-loop vs blocked-syscall timeout in README.md; (Audit A) direct Windows os.rename() + immediate inspection/reclaim, POSIX/NFSv4 ACL xattr check with follow_symlinks=False, time.time() in _timeout_err() (no disk probe on timeout=0), explicit argtypes/restype on macOS libc.gethostuuid, and fix Mkmkdir_locking() typo.

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 599afcc4, 11/11 CI green in run 50686734632, independently Approved with 0 findings remaining). Ready for Astra/human review; close on merge.
