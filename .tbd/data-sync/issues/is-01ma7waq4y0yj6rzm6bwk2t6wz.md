---
type: is
id: is-01ma7waq4y0yj6rzm6bwk2t6wz
title: "PR #17 J2: one unreadable/malformed guard-* permanently wedges tombstone cleanup (unbounded growth)"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:45.918Z
updated_at: 2026-12-19T19:26:45.918Z
---
PR #17 finding J2 (Medium) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425107603
Location: src/strif/mkdir_lock.py:1384-1442,1538-1543
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
