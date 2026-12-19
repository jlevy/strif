---
type: is
id: is-01ma7waqweyhn60620b5qcy285
title: "PR #17 J3: release returns False with the lock still held when .locktmp vanishes mid-release"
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
created_at: 2026-12-19T19:26:46.670Z
updated_at: 2026-12-19T20:01:55.655Z
started_at: 2026-12-19T20:01:48.163Z
closed_at: 2026-12-19T20:01:55.655Z
close_reason: "Fixed in PR #17 (commits b8491a9, ec48dde, df4b92e; CI 11/11 green, run 50532695681). Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780294"
resolution: null
duplicate_of: null
---
PR #17 finding J3 (Low) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425107603
Location: src/strif/mkdir_lock.py:2228-2230
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
