---
type: is
id: is-01maagq15hw1mqtemb1br9qsd2
title: Decompose acquire_mkdir_lock() monolith and tighten README / mkdir-lock-reference.md
kind: task
status: in_progress
priority: 2
version: 5
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq1gmkhbdgababgd8bhe2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:01:29.776Z
updated_at: 2026-12-20T22:15:02.081Z
started_at: 2026-12-20T20:02:09.078Z
---
Layer 3: Decompose the 416-line acquire_mkdir_lock() monolith into focused internal helpers (advances strif-1ldb). Convert Astra's replay probes (fork PID-1 collision, stale_name NFS dentry cache, alias Windows trailing dot, handoff post-commit interrupt + EIO + early signal release, two_operators concurrent release) plus all 9 adversarial guards into permanent regression tests in tests/test_mkdir_locking.py. Update README.md (measured LOC, honest scope wording, 4-way workload lock guidance, fsync=False, LockHolderState, 7 top-level exports, owner-<token>.json operator recovery, contention vs blocked-syscall timeout note, executable doctests/snippets verified).

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 599afcc4, 11/11 CI green in run 50686734632, independently Approved with 0 findings remaining). Ready for Astra/human review; close on merge.
