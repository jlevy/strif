---
type: is
id: is-01maf777z8pcwxyj0vs4kzmfdc
title: Harden Windows owner-file reads (FILE_SHARE_DELETE + FILE_FLAG_OPEN_REPARSE_POINT) and WaitForSingleObject exit-code-259 probe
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
created_at: 2026-12-22T15:51:47.431Z
updated_at: 2026-12-22T16:55:21.120Z
started_at: 2026-12-22T15:51:48.791Z
---
Layer 3 (refactor/mkdir-lock-v1-impl, PR #22): Lessons from tox-dev/filelock v4.7.0 (PR #596, #835, #839, #874). (1) Add _win_read_regular_file(path, max_bytes) using already-loaded _win_kernel32() (CreateFileW with FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE + FILE_FLAG_OPEN_REPARSE_POINT + GetFileInformationByHandle rejecting REPARSE_POINT/DIRECTORY + ReadFile) across Windows inspection, sidecar verification, and retire-receipt reads — eliminating Windows reader-vs-releaser ERROR_SHARING_VIOLATION contention and reparse-point TOCTOU. Also OR getattr(os, 'O_BINARY', 0) into os.open flags when staging owner-<token>.json. (2) In _platform_pid_info() on Windows, try OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE) first (fallback PROCESS_QUERY_LIMITED_INFORMATION on ERROR_ACCESS_DENIED) and check WaitForSingleObject(handle, 0) == WAIT_OBJECT_0 so an exited process with open parent handle and literal exit code 259 (STILL_ACTIVE) is detected as dead.

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 5f27422a, 11/11 CI green in run 51114753894, independently Approved with 0 Blocker/High/Med remaining). Close on merge.
