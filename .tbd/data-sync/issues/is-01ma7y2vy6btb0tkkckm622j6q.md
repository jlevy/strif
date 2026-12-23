---
type: is
id: is-01ma7y2vy6btb0tkkckm622j6q
title: "Live network drive verification: pytest, SIGKILL overlap oracle, Q3/Q5/Q6/Q7 checks on attached network mount + loopback NFSv3/v4.2/SMB"
kind: task
status: open
priority: 1
version: 7
labels:
  - mkdir-lock-followup
  - claude-cloud
  - linux
  - network-fs
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
  - type: blocks
    target: is-01mah5wrh5a825wreenzpbd6nv
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
created_at: 2026-12-19T19:57:25.830Z
updated_at: 2026-12-23T11:25:00.955Z
---
Execute live network-filesystem verification of strif.mkdir_lock (branch feat/mkdir-lock-v1) on the attached Linux network drive AND (where kernel/daemon support permits) loopback NFSv3, NFSv4.2, and Samba/CIFS mounts:

1. Probe and record exact mount topology:
   - Run `findmnt -T <net-dir> -o TARGET,SOURCE,FSTYPE,OPTIONS` and `stat -f <net-dir>`.
   - Record exact server/client filesystem type (NFSv3, NFSv4.x, CIFS/SMB, 9p, virtiofs, FUSE, etc.) and caching/mount options.

2. Targeted test suite on the network drive:
   - Run `UV_CONFIG_FILE="$PWD/uv.toml" uv run --locked pytest tests/test_mkdir_locking.py --basetemp=<net-dir>/pytest-tmp -v`.
   - Triage any failure carefully: distinguish protocol bugs vs test assumptions that require local-only semantics (e.g., Q3 earlier-boot reclaim MUST fail closed on a network drive!).

3. Multi-process contention & SIGKILL crash-recovery harness on the network drive:
   - Run 6-8 concurrent worker processes contending on a single lock on the network drive with random SIGKILLs.
   - Verify strict mutual exclusion using a `CLOCK_MONOTONIC` hold-interval overlap oracle (and two independent loopback NFS mounts with `nosharecache` if loopback NFSv3/v4.2 is available, mirroring tox-dev/filelock tasks/verify_filesystem.py).
   - Measure uncontended acquire+release latency (`fsync=True` vs `fsync=False`) on the network mount.

4. Network-specific invariant verification:
   - Q3: Verify `_is_verified_local_filesystem(<net-dir>)` returns `False` so different-`boot_id` records on the network drive are NEVER auto-reclaimed (fail closed to `unknown`).
   - Q5: Verify foreign sibling files (`.nfs*`, `.DS_Store`, `Thumbs.db`) inside `<lock>/` do not prevent `MkdirLock.release()` or `release_mkdir_lock(token=...)` from retiring `owner-<token>.json`.
   - Q6: Verify `ENOSPC`/`EDQUOT`/`EACCES` fallback release works cleanly on the network mount (and observe any transient `.nfs*` silly-rename behavior if another reader holds the file open).
   - Q7: Verify remount or inode reload (e.g. SMB `noserverino`) during a hold does NOT trigger false `LockLostError`.
   - Contended commit `rename(stage, lock)` errno behavior on SMB/CIFS (`EACCES`/`EPERM` vs `EEXIST`/`ENOTEMPTY`) and NFSv3/v4.2.

## Notes

Reusable harness already committed on PR #24 (feat/mkdir-lock-v1 @ 0328832): devtools/verify_network_fs.py and .github/workflows/verify-network-fs.yml (loopback NFSv4.2, NFSv3, SMB3 with nosharecache/nosharesock/noserverino + distinct superblock checks, wired into publish.yml). Run devtools/verify_network_fs.py --expect-non-local against the live Claude Code Cloud network drive AND loopback NFS/SMB if available.
