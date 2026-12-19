---
type: is
id: is-01ma7y2vy6btb0tkkckm622j6q
title: "dir_lock: run the lock test suite on loopback NFSv3, NFSv4.2, and SMB mounts in CI"
kind: task
status: open
priority: 2
version: 2
labels:
  - mkdir-lock-followup
dependencies: []
created_at: 2026-12-19T19:57:25.830Z
updated_at: 2026-12-19T21:18:52.625Z
---
Follow-up to PR #17 Review K finding K5 (option 1). The README, docstrings, and reference doc now say the lock is designed for NFS and SMB and has not been run against live mounts. Run tests/test_dir_lock.py (counter oracles, stress, reclaim) with --basetemp on loopback mounts: nfs-kernel-server with vers=3 and vers=4.2, and Samba via mount -t cifs. In particular confirm whether a Windows-semantics SMB server reports a contended directory rename as EACCES (MS-FSA FileRenameInformation, Linux cifs_rename2); the code now classifies POSIX EACCES/EPERM from the commit rename by inspecting lock_path. Update the Verification Boundary in docs/mkdir-lock-reference.md and README with what was run.

## Notes

Review I adds two cases for the live run. I12: on a Linux cifs mount of a Samba share, run one holder that cycles the lock and four waiters on the same client polling at 1 ms, and count PermissionError/EBUSY from release() (Samba can_rename() refuses a directory rename with an open file below it; the release now retries EACCES/EPERM/EBUSY for up to 1 s). I11: on NFSv4, check that a waiter that once saw the gap between a release and another host's acquisition does not spin on RENAME while the parent's attribute cache is valid (waiters now sleep after a second absent inspection in a row).
