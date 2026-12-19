---
type: is
id: is-01ma7wamw3qre213txmc4yahj8
title: "PR #17 H4: live lock_info.json parser accepts missing/unsafe lock_name; reclaimable instead of unexpected"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:43.586Z
updated_at: 2026-12-19T19:26:43.586Z
---
PR #17 finding H4 (Medium) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425090557
Location: src/strif/mkdir_lock.py:1636-1658
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
