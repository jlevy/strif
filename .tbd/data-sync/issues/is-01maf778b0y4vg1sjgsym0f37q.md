---
type: is
id: is-01maf778b0y4vg1sjgsym0f37q
title: Apply POSIX/cross-platform hygiene hardening from filelock audit (0o775 dirs, BSD O_NOFOLLOW, timing/PRNG/pruning/native-fork/overflowuid)
kind: task
status: in_progress
priority: 2
version: 3
delegate: antigravity-72e84a5c@192.168.2.55
labels: []
dependencies: []
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-22T15:51:47.807Z
updated_at: 2026-12-22T16:55:21.409Z
started_at: 2026-12-22T15:51:48.801Z
---
Layer 3 (refactor/mkdir-lock-v1-impl, PR #22): Small high-ROI hardening items from tox-dev/filelock v4.7.0 audit: (1) pass 0o775 to os.mkdir(locktmp, 0o775) and os.mkdir(candidate, 0o775) so umask 000 never creates world-writable lock dirs; (2) check _NOFOLLOW_ERRNOS (ELOOP, EMLINK, EFTYPE) for FreeBSD/NetBSD symlink refusal; (3) reject bool and values > threading.TIMEOUT_MAX in _validate_timing() to prevent Windows time.sleep() OverflowError; (4) replace random.uniform(0.5, 1.5) with 0.5 + secrets.randbelow(1001) / 1000.0 so locking never mutates global random.seed() state; (5) cap _prune_expired_sidecars() to 64 candidates per acquire (prevent crash-storm stalls), guard _RELEASE_LOCKS against native C fork() via _release_locks_pid != os.getpid(), fail closed when own_uid == /proc/sys/kernel/overflowuid under a sticky parent, and sync README.md measured LOC.

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 5f27422a, 11/11 CI green in run 51114753894, independently Approved with 0 Blocker/High/Med remaining). Close on merge.
