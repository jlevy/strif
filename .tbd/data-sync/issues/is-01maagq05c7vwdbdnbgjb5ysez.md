---
type: is
id: is-01maagq05c7vwdbdnbgjb5ysez
title: Fix mkdir_lock/v1.0 wire schema rigidity (case-insensitive boot UUIDs, optional nullable owner keys)
kind: task
status: in_progress
priority: 1
version: 3
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq15hw1mqtemb1br9qsd2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:01:28.747Z
updated_at: 2026-12-20T20:02:09.047Z
started_at: 2026-12-20T20:02:09.047Z
---
Before freezing mkdir_lock/v1.0: (1) accept case-insensitive hyphenated exact kernel boot UUIDs and normalize .lower() before comparison instead of enforcing Linux-lowercase / macOS-uppercase (src/strif/mkdir_locking.py:204-205,472-483); (2) treat omitted nullable owner keys (machine_id, boot_id, pidns, timens, start_ticks, create_time) as None on read while strictly validating types and format whenever present, improving polyglot interop and v1.x forward compatibility.
