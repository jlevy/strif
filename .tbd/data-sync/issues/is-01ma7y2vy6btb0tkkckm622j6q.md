---
type: is
id: is-01ma7y2vy6btb0tkkckm622j6q
title: "Live network drive verification: pytest, SIGKILL overlap oracle, Q3/Q5/Q6/Q7 checks on attached network mount + loopback NFSv3/v4.2/SMB"
kind: task
status: open
priority: 1
version: 9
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
updated_at: 2026-12-23T13:07:52.619Z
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

Loopback NFSv4.2, NFSv3, and SMB 3.0 (including noserverino) are NOW ALREADY VERIFIED 100% GREEN in CI (.github/workflows/verify-network-fs.yml, PR #24 @ 1e8705e). Focus this task specifically on the REAL attached Claude Code Cloud network drive:
1. Record exact findmnt -T <net-dir> -o TARGET,SOURCE,FSTYPE,OPTIONS and stat -f <net-dir>.
2. Run UV_CONFIG_FILE="$PWD/uv.toml" uv run --locked python devtools/verify_network_fs.py --self-test-broken-lock <net-dir> AND --expect-non-local --processes 6 --holds 40 --sigkill-seconds 10 --json-out cloud-netfs.json <net-dir>.
3. Run UV_CONFIG_FILE="$PWD/uv.toml" uv run --locked pytest tests/test_mkdir_locking.py --basetemp=<net-dir>/pytest-tmp -v (skipping local-only tests only if confirmed local-FS-only, e.g. Q3 earlier-boot reclaim).
4. Check Q3 (_is_verified_local_filesystem == False), Q5 foreign siblings, Q6 ENOSPC/fallback, and latency/strace on the real network drive. File concrete bug beads for any new defect.

---

2026-12-23: NOT RUN. The Claude Code Cloud container had no network drive mounted: only virtio ext4 (/dev/vda) and tmpfs, and the kernel lacks NFS/CIFS clients. Needs a Linux host with the real drive mounted. Loopback FUSE results are in strif-cwfo notes and do not satisfy this bead.
