---
type: is
id: is-01ma7waq4y0yj6rzm6bwk2t6wz
title: "PR #17 J2: one unreadable/malformed guard-* permanently wedges tombstone cleanup (unbounded growth)"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
hold: null
hold_until: null
created_at: 2026-12-19T19:26:45.918Z
updated_at: 2026-12-19T20:01:55.652Z
started_at: 2026-12-19T20:01:48.160Z
closed_at: 2026-12-19T20:01:55.652Z
close_reason: "Fixed in PR #17 (commits b8491a9, ec48dde, df4b92e; CI 11/11 green, run 50532695681). Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780294"
resolution: null
duplicate_of: null
---
PR #17 finding J2 (Medium) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425107603
Location: src/strif/mkdir_lock.py:1384-1442,1538-1543
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
