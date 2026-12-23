---
type: is
id: is-01mahtg5vyd47x8t0vaax39zj6
title: Add explicit NFSv4.1 (vers=4.1) coverage to loopback/pre-release gate (AWS EFS / Azure Files / GCP Filestore)
kind: task
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T16:07:11.997Z
updated_at: 2026-12-23T17:38:42.768Z
started_at: 2026-12-23T16:08:50.947Z
closed_at: 2026-12-23T17:38:42.768Z
close_reason: "Done and passing in CI on PR #25: hung workers fail, recovery through every mount, SMB broken-lock probe, mount options recorded; vfat/exfat/btrfs/xfs/tmpfs/overlayfs job (loopback.sh disks); NFSv4.1 loopback and two-host contention-nfs41 pass; stale-cache fuzz ~39,700 steps in CI with no stall."
resolution: null
duplicate_of: null
---
User request (2026-12-23): this is a pre-release gate, so explicitly cover NFSv4.1 (vers=4.1) in addition to NFSv4.2 and NFSv3 because AWS EFS, Azure Files (NFS), and GCP Filestore Enterprise use NFSv4.1.

Handed to claude-code@vm (owner of PR #25 / devtools/netfs/loopback.sh and multihost_lab.py):
1. Add vers=4.1 to devtools/netfs/loopback.sh (two nosharecache mounts + overlap oracle, SIGKILL stress, and invariants alongside 4.2 and 3) so the pre-release gate in .github/workflows/verify-network-fs.yml covers NFSv4.2, NFSv4.1, and NFSv3.
2. Optionally add a quick NFSv4.1 contention + SIGKILL run in multihost_lab.py if time permits.
3. Update the Verification Boundary in docs/mkdir-lock-reference.md and docs/network-fs-qa.md once green.
