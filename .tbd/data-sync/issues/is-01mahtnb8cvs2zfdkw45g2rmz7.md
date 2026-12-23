---
type: is
id: is-01mahtnb8cvs2zfdkw45g2rmz7
title: Verify or drop the 'Safe on FAT/exFAT' claim for mkdir_lock
kind: task
status: closed
priority: 2
version: 4
delegate: claude-code@vm
labels:
  - mkdir-lock-followup
  - claude-cloud
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T16:10:01.356Z
updated_at: 2026-12-23T17:38:42.764Z
started_at: 2026-12-23T16:35:15.627Z
closed_at: 2026-12-23T17:38:42.764Z
close_reason: "Done and passing in CI on PR #25: hung workers fail, recovery through every mount, SMB broken-lock probe, mount options recorded; vfat/exfat/btrfs/xfs/tmpfs/overlayfs job (loopback.sh disks); NFSv4.1 loopback and two-host contention-nfs41 pass; stale-cache fuzz ~39,700 steps in CI with no stall."
resolution: null
duplicate_of: null
---
README and docs/mkdir-lock-reference.md claim FAT/exFAT safety; no test or run supports it (review X6). The cloud container kernel has no FAT driver. Plan: run verify_network_fs.py on a vfat loop mount in the VM lab.

## Notes

Assigned to claude-code@vm (has QEMU Linux VM kernel with vfat loop mount).
