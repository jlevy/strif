---
type: is
id: is-01ma7y2vy6btb0tkkckm622j6q
title: "dir_lock: run the lock test suite on loopback NFSv3, NFSv4.2, and SMB mounts in CI"
kind: task
status: open
priority: 2
version: 4
labels:
  - mkdir-lock-followup
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
created_at: 2026-12-19T19:57:25.830Z
updated_at: 2026-12-23T09:17:23.253Z
---
Follow-up to PR #17 Review K finding K5 (option 1). The README, docstrings, and reference doc now say the lock is designed for NFS and SMB and has not been run against live mounts. Run tests/test_dir_lock.py (counter oracles, stress, reclaim) with --basetemp on loopback mounts: nfs-kernel-server with vers=3 and vers=4.2, and Samba via mount -t cifs. In particular confirm whether a Windows-semantics SMB server reports a contended directory rename as EACCES (MS-FSA FileRenameInformation, Linux cifs_rename2); the code now classifies POSIX EACCES/EPERM from the commit rename by inspecting lock_path. Update the Verification Boundary in docs/mkdir-lock-reference.md and README with what was run.

## Notes

Harness lesson from tox-dev/filelock v4.7.0 (tasks/verify_filesystem.py): mount two loopback NFS clients with nosharecache and use a CLOCK_MONOTONIC hold-interval overlap oracle to verify strict mutual exclusion independently of NFS file-data caching.
