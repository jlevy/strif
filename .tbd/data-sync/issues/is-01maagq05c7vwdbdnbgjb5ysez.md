---
type: is
id: is-01maagq05c7vwdbdnbgjb5ysez
title: Fix mkdir_lock/v1.0 wire schema rigidity (case-insensitive boot UUIDs, optional nullable owner keys)
kind: task
status: in_progress
priority: 1
version: 5
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq15hw1mqtemb1br9qsd2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:01:28.747Z
updated_at: 2026-12-20T22:15:01.313Z
started_at: 2026-12-20T20:02:09.047Z
---
Layer 3: Before freezing mkdir_lock/v1.0: (1) accept case-insensitive RFC 4122 hyphenated exact kernel boot UUIDs on both Linux and macOS and normalize .lower() before comparison; (2) treat omitted nullable owner keys (machine_id, boot_id, pidns, timens, start_ticks, create_time) as None on read while strictly validating types/formats whenever present AND preserving unknown-key ignoring at top level and inside owner for mkdir_lock/v1.x forward compatibility.

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 599afcc4, 11/11 CI green in run 50686734632, independently Approved with 0 findings remaining). Ready for Astra/human review; close on merge.
