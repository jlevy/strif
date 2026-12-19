---
type: is
id: is-01ma7wav4kgvr383976yv53eg4
title: "PR #17 K2: strif.mkdir_lock is both function and submodule; two constants reachable only through shadowed name"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:50.003Z
updated_at: 2026-12-19T19:26:50.003Z
---
PR #17 finding K2 (Medium) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425328077
Location: src/strif/__init__.py:4-13; src/strif/mkdir_lock.py:90-101
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
