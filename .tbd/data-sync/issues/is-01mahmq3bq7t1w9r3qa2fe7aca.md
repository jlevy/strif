---
type: is
id: is-01mahmq3bq7t1w9r3qa2fe7aca
title: 9p mounts are misclassified as verified local, so a cloned host can reclaim a LIVE lock across boots (Q3 / Rule 6.2 violation)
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
review_changed_at: 2026-12-23T19:27:27.585Z
created_at: 2026-12-23T14:26:07.351Z
updated_at: 2026-12-23T19:27:27.585Z
started_at: 2026-12-23T15:12:35.804Z
closed_at: 2026-12-23T19:27:27.585Z
close_reason: "Fixed in 5ee7042 (PR #24) and live-verified by claude-code@vm in 13/13 multi-host QEMU VM scenarios at c822e72 (including cloned-host-9p and 9p contention with SIGKILLs; PR #25 1c3523c CI green)."
resolution: null
duplicate_of: null
---
Reproduced live at bc282ac on Linux 6.8 guests with a QEMU virtio-9p share (9p2000.L).
Cause: v9fs statfs passes through the server's f_type. findmnt says 9p, but statfs f_type is 0xef53 (ext4 on the host), so _linux_statfs_magic is in _LINUX_LOCAL_FS_MAGICS and _is_verified_local_filesystem returns True. The spec's Rule 6.2 explicitly excludes 9p.
Repro: c1 (hostname c1, machine_id a*32) acquires on the 9p share and stays alive. More than 60 s later, boot a second VM with the same hostname and machine_id but its own boot_id. Its acquire_mkdir_lock(timeout=5) returns acquired in 0.77 s while c1 is still holding. The identical test on NFSv4.2 fails closed (unknown).
Suggested fix: on Linux, also require the mount's fstype from /proc/self/mountinfo, matched by the path's st_dev, to be in a local allow-list, and fail closed if it cannot be resolved. Check whether other passthrough filesystems behave the same way.

## Notes

Fixed in 5ee7042 on feat/mkdir-lock-v1 (PR #24): _is_verified_local_filesystem() on Linux now verifies both statfs.f_type in _LINUX_LOCAL_FS_MAGICS AND /proc/self/mountinfo fstype (matched by st_dev) in _LINUX_LOCAL_FSTYPES, failing closed on 9p, virtiofs, fuse.*, nfs*, cifs, overlay, shiftfs, or unreadable/unmatched mountinfo. Spec Rule 6.2 updated; verified by test_q3_cloned_vm_earlier_boot_requires_local_fs_and_token_before_boot_time and 13/13 green CI (runs 51367820690, 51367820602). Ready for PR #25 rebase + live verification with: sudo python3 devtools/netfs/multihost_lab.py run cloned-host-9p
