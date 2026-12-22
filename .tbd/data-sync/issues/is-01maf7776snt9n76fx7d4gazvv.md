---
type: is
id: is-01maf7776snt9n76fx7d4gazvv
title: Update docs/mkdir-lock-reference.md comparison table for tox-dev/filelock v4.7.0 (incl. StrictSoftFileLock & SoftFileLease) and Tier A spec notes
kind: task
status: in_progress
priority: 1
version: 6
delegate: antigravity-72e84a5c@192.168.2.55
labels: []
dependencies:
  - type: blocks
    target: is-01maf777kgxmmmyhn975cfyvcy
  - type: blocks
    target: is-01maf777z8pcwxyj0vs4kzmfdc
  - type: blocks
    target: is-01maf778b0y4vg1sjgsym0f37q
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-22T15:51:46.647Z
updated_at: 2026-12-22T16:55:20.561Z
started_at: 2026-12-22T15:51:48.765Z
---
Layer 2 (docs/mkdir-lock-v1-spec, PR #21): Replace the stale, dense comparison table (docs/mkdir-lock-reference.md:121-129) with a crisp 6-column table accurately comparing strif.mkdir_lock against tox-dev/filelock v4.7.0 (FileLock, SoftFileLock v4, StrictSoftFileLock v4, SoftFileLease v4, plus ReadWriteLock/SoftReadWriteLock), flufl.lock, Git .lock, SQLite WAL, and Server DB/CAS, verified firsthand from tox-dev/filelock@4e5a605. Document Tier A hardening invariants: rejecting bind-mounted Linux boot_id, 0o775 umask-masked lock dir creation, BSD O_NOFOLLOW errnos, Windows FILE_SHARE_DELETE + FILE_FLAG_OPEN_REPARSE_POINT inspection, and rejecting bool / > threading.TIMEOUT_MAX timing arguments.

## Notes

Delivered on Stack #23 Layer 2 PR #21 (branch docs/mkdir-lock-v1-spec @ 20defb1c, 11/11 CI green in run 51114758848, independently Approved). Includes source-verified table for tox-dev/filelock v4.7.0, flufl.lock 10.0.0, node-proper-lockfile v4.1.2, and Git lockfile.c. Close on merge.
