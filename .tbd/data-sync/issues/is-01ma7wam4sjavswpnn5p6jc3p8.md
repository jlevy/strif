---
type: is
id: is-01ma7wam4sjavswpnn5p6jc3p8
title: "PR #17 H3: single ENOENT on lock_info.json during lost-rename recovery discards staged identity and strands the lock"
kind: bug
status: open
priority: 1
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:42.841Z
updated_at: 2026-12-19T19:26:42.841Z
---
PR #17 finding H3 (High) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425090557
Location: src/strif/mkdir_lock.py:1677-1678,2022-2025
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
