---
type: is
id: is-01maagq15hw1mqtemb1br9qsd2
title: Decompose acquire_mkdir_lock() monolith and tighten README / mkdir-lock-reference.md
kind: task
status: in_progress
priority: 2
version: 3
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq1gmkhbdgababgd8bhe2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:01:29.776Z
updated_at: 2026-12-20T20:02:09.078Z
started_at: 2026-12-20T20:02:09.078Z
---
Decompose the 416-line acquire_mkdir_lock() monolith into focused internal helpers (advances strif-1ldb). Update README.md (fix stale ~5,000 loc -> actual LOC, honest scope wording, document LockTimeoutError.holder_state and fsync=False, remove misleading nobarrier ~1ms headline claim). Tighten duplicated Part 1 prose in docs/mkdir-lock-reference.md, sync Part 2 mkdir_lock/v1.0 spec to the cleaned schema/API, qualify unverified live NFS/SMB testing (strif-3gkl), and state one clear flock-vs-mkdir_lock stance (mkdir_lock as default portable mutex; OS kernel locks scoped narrowly as host-local-only exception) so tbd#387 can align directly without contradiction.
