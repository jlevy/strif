---
type: is
id: is-01ma7wamw3qre213txmc4yahj8
title: "PR #17 H4: live lock_info.json parser accepts missing/unsafe lock_name; reclaimable instead of unexpected"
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
created_at: 2026-12-19T19:26:43.586Z
updated_at: 2026-12-19T20:01:54.876Z
started_at: 2026-12-19T20:01:48.150Z
closed_at: 2026-12-19T20:01:54.876Z
close_reason: "Fixed in PR #17 (commit b8491a9; head df4b92e, CI 11/11 green, run 50532695681). Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780133"
resolution: null
duplicate_of: null
---
PR #17 finding H4 (Medium) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425090557
Location: src/strif/mkdir_lock.py:1636-1658
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
