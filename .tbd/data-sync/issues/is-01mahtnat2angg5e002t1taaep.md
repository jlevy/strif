---
type: is
id: is-01mahtnat2angg5e002t1taaep
title: "Network harness: fail on hung workers, check recovery on every mount, SMB negative probe"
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
created_at: 2026-12-23T16:10:00.898Z
updated_at: 2026-12-23T17:38:42.756Z
started_at: 2026-12-23T16:35:15.284Z
closed_at: 2026-12-23T17:38:42.756Z
close_reason: "Done and passing in CI on PR #25: hung workers fail, recovery through every mount, SMB broken-lock probe, mount options recorded; vfat/exfat/btrfs/xfs/tmpfs/overlayfs job (loopback.sh disks); NFSv4.1 loopback and two-host contention-nfs41 pass; stale-cache fuzz ~39,700 steps in CI with no stall."
resolution: null
duplicate_of: null
---
Review finding X8 on PR 24. devtools/verify_network_fs.py joins kill-phase workers for 10 s, then kills them without failing; checks recovery through mounts[0] only. The SMB job has no broken-lock probe and no pytest run. Also record FSTYPE and mount options in the output (X20).

## Notes

Assigned to claude-code@vm (owner of PR #25 / verify_network_fs.py harness).
