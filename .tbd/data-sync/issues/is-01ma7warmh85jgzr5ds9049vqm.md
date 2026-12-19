---
type: is
id: is-01ma7warmh85jgzr5ds9049vqm
title: "PR #17 J4: lock_info.json and guard-* are world-readable and expose host/pid/boot_id/pidns"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
hold: null
hold_until: null
created_at: 2026-12-19T19:26:47.441Z
updated_at: 2026-12-19T20:01:55.657Z
started_at: 2026-12-19T20:01:48.166Z
closed_at: 2026-12-19T20:01:55.657Z
close_reason: "Fixed in PR #17 (commits b8491a9, ec48dde, df4b92e; CI 11/11 green, run 50532695681). Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780294"
resolution: null
duplicate_of: null
---
PR #17 finding J4 (Low) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425107603
Location: src/strif/mkdir_lock.py:1612,1225
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
