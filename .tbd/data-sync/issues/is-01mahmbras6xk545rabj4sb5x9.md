---
type: is
id: is-01mahmbras6xk545rabj4sb5x9
title: Snapshot-cloned VMs on shared storage reclaim each other's LIVE locks (same boot_id); reproduced on real NFSv4.2
kind: bug
status: closed
priority: 1
version: 5
delegate: antigravity-72e84a5c@spud10.local
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
review: null
review_changed_at: 2026-12-23T16:33:23.133Z
created_at: 2026-12-23T14:19:55.609Z
updated_at: 2026-12-23T16:33:23.133Z
started_at: 2026-12-23T15:12:36.411Z
closed_at: 2026-12-23T16:33:23.133Z
close_reason: Maintainer confirmed Option (b) (keep same-host SIGKILL recovery on NFS/SMB/overlayfs, read host and machine_id live for pre-snapshot processes in cdf874d, and document the live RAM-snapshot/CRIU and Windows sysprep requirement prominently in README.md, docs/mkdir-lock-reference.md, and docstrings). Confirmed 13/13 green CI (runs 51381673709, 51381673732).
resolution: null
duplicate_of: null
---
Reproduced live at bc282ac. One QEMU VM was snapshotted after boot and restored twice, giving two running VMs with the same hostname, machine_id, boot_id and PID namespace inode. Both mounted one kernel NFSv4.2 export.
1. A: acquire_mkdir_lock succeeds, pid 119, stays alive and holding.
2. B: acquire_mkdir_lock(timeout=5) returns acquired after 0.75 s. PID 119 does not exist on B, so B judges A's holder dead and reclaims it.
3. A is still inside its critical section; its lock directory is gone; A.release() returns False.
Result: two holders at once.

This is a documented limit, not a surprise to the spec: docs/mkdir-lock-reference.md ('Unique machine IDs and cloned images') says snapshot clones need unique machine IDs or reclaim_dead=False. README.md does not mention it. Rule 6.2 gates earlier-boot reclaim on a verified local filesystem; Rule 6.3 same-boot reclaim has no such gate.

Decision for the maintainer before v1.0 freezes:
(a) Gate same-boot reclaim on verified local filesystems too. Closes the hole, but ends automatic crash recovery on NFS, SMB, FUSE and overlayfs.
(b) Keep the behaviour and put the requirement prominently in README and the mkdir_lock docstring.
(c) Make same-boot reclaim off verified local filesystems an explicit opt-in.

## Notes

Landed Option (b) documentation in 5ee7042 on feat/mkdir-lock-v1 (PR #24): prominently documented in README.md, docs/mkdir-lock-reference.md, and mkdir_lock()/acquire_mkdir_lock() docstrings that cold-booted clones fail closed on shared mounts while live RAM-snapshot/CRIU clones sharing a mount with an identical boot_id require unique machine IDs or reclaim_dead=False (preserving same-host SIGKILL crash recovery on NFS/SMB/overlayfs). Awaiting maintainer sign-off on Option (b) vs (a)/(c).
