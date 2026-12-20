---
type: is
id: is-01maaknsfh98y48hsrybwm53hg
title: "Author unified first-principles design rationale and normative mkdir_lock/v1.0 spec (Layer 2: docs/mkdir-lock-v1-spec)"
kind: task
status: in_progress
priority: 1
version: 4
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maaknt07w4ng9crpzera3maz
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:53:14.864Z
updated_at: 2026-12-20T22:15:00.550Z
started_at: 2026-12-20T20:53:19.036Z
---
Rewrite and tighten docs/mkdir-lock-reference.md on stacked Layer 2 (docs/mkdir-lock-v1-spec, commit 4044321): 4-way workload lock selection (aligning local flock vs mkdir_lock vs DB/CAS), first-principles derivation of <lock>/owner-<token>.json + .<lock>.locktmp/retire-<attempt_id>.json, all 9 adversarial guards, Astra P1-P9 invariants, omission of STRIF_LOCK_INSTANCE_ID from v1.0, opt-in fsync=False, case-insensitive boot UUIDs, optional nullable owner keys with v1.x unknown-key ignoring, 7 core top-level exports, and candid verification/latency boundaries. Shrunk from 1,232 lines (12,460 words) to 913 lines (6,689 words).

## Notes

Delivered on Stack #23 Layer 2 PR #21 (branch docs/mkdir-lock-v1-spec @ 1aee22fd, 11/11 CI green in run 50686733729, independently Approved). Ready for Astra/human review; close on merge.
