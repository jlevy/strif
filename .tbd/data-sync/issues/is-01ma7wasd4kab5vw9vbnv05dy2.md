---
type: is
id: is-01ma7wasd4kab5vw9vbnv05dy2
title: "PR #17 J5: a lock named like another lock's admin dir (.<name>.locktmp) aliases it"
kind: bug
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:48.228Z
updated_at: 2026-12-19T19:26:48.228Z
---
PR #17 finding J5 (Low) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425107603
Location: src/strif/mkdir_lock.py:675-676,641-659
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
