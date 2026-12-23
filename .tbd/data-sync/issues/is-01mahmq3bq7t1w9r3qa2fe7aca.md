---
type: is
id: is-01mahmq3bq7t1w9r3qa2fe7aca
title: 9p mounts are misclassified as verified local, so a cloned host can reclaim a LIVE lock across boots (Q3 / Rule 6.2 violation)
kind: bug
status: in_progress
priority: 1
version: 2
delegate: antigravity-72e84a5c@spud10.local
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T14:26:07.351Z
updated_at: 2026-12-23T15:12:35.805Z
started_at: 2026-12-23T15:12:35.804Z
---
Reproduced live at bc282ac on Linux 6.8 guests with a QEMU virtio-9p share (9p2000.L).
Cause: v9fs statfs passes through the server's f_type. findmnt says 9p, but statfs f_type is 0xef53 (ext4 on the host), so _linux_statfs_magic is in _LINUX_LOCAL_FS_MAGICS and _is_verified_local_filesystem returns True. The spec's Rule 6.2 explicitly excludes 9p.
Repro: c1 (hostname c1, machine_id a*32) acquires on the 9p share and stays alive. More than 60 s later, boot a second VM with the same hostname and machine_id but its own boot_id. Its acquire_mkdir_lock(timeout=5) returns acquired in 0.77 s while c1 is still holding. The identical test on NFSv4.2 fails closed (unknown).
Suggested fix: on Linux, also require the mount's fstype from /proc/self/mountinfo, matched by the path's st_dev, to be in a local allow-list, and fail closed if it cannot be resolved. Check whether other passthrough filesystems behave the same way.
