---
type: is
id: is-01mah5wqryhhe001v96p1m2z8h
title: "Linux local verification: full suite, real PID/user namespaces, Review Q probes, and SIGKILL witness harness"
kind: task
status: closed
priority: 1
version: 6
delegate: claude-code@vm
labels:
  - claude-cloud
  - linux
dependencies:
  - type: blocks
    target: is-01mah5wrh5a825wreenzpbd6nv
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T10:07:03.453Z
updated_at: 2026-12-23T13:07:53.584Z
started_at: 2026-12-23T12:58:15.536Z
closed_at: 2026-12-23T13:07:53.583Z
close_reason: "Local Linux verification complete; report on PR #24 and in strif-cwfo notes"
resolution: null
duplicate_of: null
---
Run the complete strif.mkdir_lock verification pass on Linux local filesystems (ext4, tmpfs, and overlayfs if available) on branch feat/mkdir-lock-v1:

1. Full suite & lint:
   - `UV_CONFIG_FILE="$PWD/uv.toml" uv lock --check`
   - `UV_CONFIG_FILE="$PWD/uv.toml" uv run --locked python devtools/lint.py --check`
   - `UV_CONFIG_FILE="$PWD/uv.toml" uv run --locked pytest -v`
   - Confirm Linux-specific tests execute (NOT skipped): real nested PID namespace fork/inherit tests (`unshare`), authentic vs bind-mounted `boot_id` tests, `hidepid=2` / `start_ticks` tests, `fsync=True` default tests.

2. Multi-process & multi-thread SIGKILL witness harness:
   - Run 6-8 concurrent processes (and 4 processes x 4 threads) contending on one lock while randomly sending SIGKILL every 20-200ms, guarded by BOTH a non-blocking kernel `flock` witness AND a `CLOCK_MONOTONIC` hold-interval overlap oracle across ext4, tmpfs, and overlayfs.
   - Verify 0 exclusion violations, 0 wedges, clean recovery within 10ms after kills stop, and only expected bounded `stage-*`/`retire-*` leftovers.

3. Live Linux verification of Review Q fixes:
   - Q1: Linux `create_time`-only record (`start_ticks=None`) under forward `btime` step -> `unknown`, NEVER reclaimed.
   - Q3: `_is_verified_local_filesystem()` returns True on ext4/tmpfs and False on overlayfs/FUSE/network mounts; cloned-VM different `boot_id` with recent token is NEVER reclaimed even on ext4.
   - Q4: Loopback ext4 power-cut simulation (if root/loopback available) confirming `fsync=True` default avoids 0-byte `owner-<token>.json`.
   - Q6: tmpfs inode-exhaustion (`ENOSPC`) release fallback succeeds via direct token-named unlink + rmdir.
   - Q7: Remount / `(st_dev, st_ino)` change during hold still releases cleanly without false `LockLostError`.
   - Q12/Q13/Q15/Q16: Bounded empty-mountpoint spin (no 100% CPU), `EMFILE` -> `holder_state='unknown'`, prune throttling, and `strace -c` syscall count measurement on an uncontended acquire+release cycle and a contention poll.

## Notes

Target PR #24 @ 1e8705e (feat/mkdir-lock-v1). Regular Linux CI (Python 3.11-3.15 + real unshare namespaces) is already green; focus local Linux verification on:
1. Multi-process/multi-thread SIGKILL witness harness on ext4, tmpfs, and overlayfs.
2. strace -c syscall counts + uncontended fsync=True vs fsync=False latencies.
3. Loopback ext4 power-cut simulation (if root/loopback available) confirming fsync=True default avoids 0-byte owner records.
4. Confirm Q1 (Linux create_time-only btime shift -> unknown) and Q3 (_is_verified_local_filesystem True on ext4/tmpfs, False on overlayfs/FUSE/network).

---

2026-12-23: Done at 06f24ee, suites rerun at 89dee6e. 26,401 holds / 1,374 SIGKILLs, 0 violations on ext4, tmpfs, overlayfs. Exceptions: 4x4 recovery took 16-22 ms (target 10 ms), and acquire under EMFILE raises OSError rather than reporting holder_state=unknown. Full report in strif-cwfo notes and on PR #24.
