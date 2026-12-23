---
type: is
id: is-01mahg6teh7sd6hay8v4008y2d
title: "sshfs: lock pytest suite has 9 failures, incl. release ENOENT under artificial .locktmp rmdir hammer"
kind: task
status: closed
priority: 3
version: 3
delegate: antigravity-72e84a5c@spud10.local
labels:
  - network-fs
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
review: null
created_at: 2026-12-23T13:07:19.633Z
updated_at: 2026-12-23T15:25:58.453Z
started_at: 2026-12-23T14:13:22.013Z
closed_at: 2026-12-23T15:25:58.453Z
close_reason: Excluded sshfs/SFTP FUSE explicitly in README.md, docs/mkdir-lock-reference.md (with libfuse/sshfs 3.7.3 + OpenSSH sftp-server.c citations), and docstrings in 5ee7042; reordered _retire_lock() to 0 intervening syscalls while .locktmp is empty; added mkfifo portability skip guard. Confirmed 13/13 CI green (runs 51367820690, 51367820602).
resolution: null
duplicate_of: null
---
On two fuse.sshfs mounts of one directory (sshfs 3.7.3, local SFTP pipe, default caching) at 06f24ee: verify_network_fs.py passes (240/240 oracle, 669 holds / 79 SIGKILLs, 0 overlaps) but tests/test_mkdir_locking.py --basetemp=<sshfs> gives 9 failed, 236 passed, 6 skipped. One is the Q3 local-only test, now gated. test_locktmp_concurrent_rmdir_race_live_stress_and_fault_injection passes its real 1000-iteration stress, then release() raises ENOENT ('vanished during release', lock still held) under a background thread that rmdirs .locktmp every 0.5 ms. The other 7 were not individually root-caused; error output points to FIFO, errno-mapping, file-mode, path-length and timestamp assumptions: fifo_owner_file, locktmp_name_max, timeout_message_neutralizes, zero_length_crash_leftovers, waiter_sleeps_after_repeated_absent, waiter_fails_fast_shut_out, guard_3_owner_file_mode. sshfs is not a claimed mount; decide whether to support or exclude it.
