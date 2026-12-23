---
type: is
id: is-01mah31r8j58qn14v0h5gf0e7v
title: "Review Q (Layer 3): fix Q12 empty-dir spin, Q13 I/O error -> unknown, Q14 own-token check, Q15 prune throttle, and Q16 cached process identity"
kind: bug
status: closed
priority: 1
version: 4
delegate: antigravity-72e84a5c@spud10.local
labels: []
dependencies:
  - type: blocks
    target: is-01mah31rjt6abf2wdqt2df5p3m
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
review: null
created_at: 2026-12-23T09:17:22.065Z
updated_at: 2026-12-23T11:24:59.346Z
started_at: 2026-12-23T10:01:22.319Z
closed_at: 2026-12-23T11:24:59.346Z
close_reason: "Delivered on Layer 3 (PR #22 @ fc1e83f, 11/11 CI green, independently approved) and included in standalone PR #24 (0328832)."
resolution: null
duplicate_of: null
---
Layer 3 (refactor/mkdir-lock-v1-impl, PR #22): (Q12) Sleep on failed rmdir of an unremovable empty <lock> (retry immediately only after rmdir succeeds; prevents 100% CPU spin on mount points / Windows open handles). (Q13) Give inspection OSError (EMFILE, EIO, soft NFS timeout) its own kind mapped to holder_state='unknown' (keep 'invalid' strictly for read-and-rejected content). (Q14) Check for own token in _handle_contention after EEXIST/ENOTEMPTY. (Q15) Throttle _prune_expired_sidecars() to at most once per retention/4 per path per process and skip pruning on timeout==0. (Q16) Cache constant per-process /proc/platform identity per _fork_generation and compare start_ticks before reading btime.
