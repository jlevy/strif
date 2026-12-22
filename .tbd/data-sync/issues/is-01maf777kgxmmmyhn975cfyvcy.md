---
type: is
id: is-01maf777kgxmmmyhn975cfyvcy
title: Harden Linux procfs liveness checks (reject bind-mounted boot_id, split status on '\n', distinguish timens ENOENT vs EACCES)
kind: bug
status: in_progress
priority: 1
version: 3
delegate: antigravity-72e84a5c@192.168.2.55
labels: []
dependencies: []
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-22T15:51:47.055Z
updated_at: 2026-12-22T16:55:20.843Z
started_at: 2026-12-22T15:51:48.779Z
---
Layer 3 (refactor/mkdir-lock-v1-impl, PR #22): Lessons from tox-dev/filelock v4.7.0 (PR #1063, #836, #1054). (1) In _local_boot_id() on Linux, verify /proc/sys/kernel/random/boot_id shares st_dev with /proc and has no mountpoint in /proc/self/mountinfo, returning None if bind-mounted or unreadable so Rule 6.2 cannot evict a live holder in systemd-nspawn/LXCFS containers sharing --pid=host. (2) Replace status.splitlines() with status.split('\n') in _nstgid_names_only() (and /proc/stat parsing) so crafted prctl(PR_SET_NAME) task names containing \r/\x0b/\u2028 cannot spoof NStgid:. (3) Read /proc/thread-self/ns/time (fallback /proc/self/ns/time) and distinguish FileNotFoundError (kernel < 5.6) from non-ENOENT errors (EACCES), failing closed in _probe_owner_liveness() when timens cannot be confirmed.

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 5f27422a, 11/11 CI green in run 51114753894, independently Approved with 0 Blocker/High/Med remaining). Close on merge.
