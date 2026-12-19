---
type: is
id: is-01ma7warmh85jgzr5ds9049vqm
title: "PR #17 J4: lock_info.json and guard-* are world-readable and expose host/pid/boot_id/pidns"
kind: bug
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:47.441Z
updated_at: 2026-12-19T19:26:47.441Z
---
PR #17 finding J4 (Low) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425107603
Location: src/strif/mkdir_lock.py:1612,1225
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
