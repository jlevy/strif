---
type: is
id: is-01ma7wajmn57cfdt1xx69ywv1a
title: "PR #17 H1: forked child unwinding a `with mkdir_lock()` releases the parent's live lock"
kind: bug
status: closed
priority: 0
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
hold: null
hold_until: null
created_at: 2026-12-19T19:26:41.301Z
updated_at: 2026-12-19T20:01:54.865Z
started_at: 2026-12-19T20:01:48.136Z
closed_at: 2026-12-19T20:01:54.865Z
close_reason: "Fixed in PR #17 (commit b8491a9; head df4b92e, CI 11/11 green, run 50532695681). Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780133"
resolution: null
duplicate_of: null
---
PR #17 finding H1 (Blocker) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425090557
Location: src/strif/mkdir_lock.py:2345-2347
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
