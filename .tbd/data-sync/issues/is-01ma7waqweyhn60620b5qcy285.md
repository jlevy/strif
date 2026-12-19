---
type: is
id: is-01ma7waqweyhn60620b5qcy285
title: "PR #17 J3: release returns False with the lock still held when .locktmp vanishes mid-release"
kind: bug
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:46.670Z
updated_at: 2026-12-19T19:26:46.670Z
---
PR #17 finding J3 (Low) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425107603
Location: src/strif/mkdir_lock.py:2228-2230
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
