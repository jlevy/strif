---
type: is
id: is-01ma7watdgcd3bccp56t9dayd3
title: "PR #17 K1: cross-user locking breaks under contention; same-user precondition undocumented"
kind: bug
status: open
priority: 1
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:49.264Z
updated_at: 2026-12-19T19:26:49.264Z
---
PR #17 finding K1 (High) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425328077
Location: src/strif/mkdir_lock.py:741,1591,1225,2029-2039,2231-2238,1854-1862; README.md:416
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
