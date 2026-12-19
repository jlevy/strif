---
type: is
id: is-01ma7way48c56kh7mea9av7w9m
title: "PR #17 K6: recovery scope, fork, reentrancy, timeout edges, and operator procedure undocumented"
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
created_at: 2026-12-19T19:26:53.064Z
updated_at: 2026-12-19T20:01:56.479Z
started_at: 2026-12-19T20:01:48.185Z
closed_at: 2026-12-19T20:01:56.479Z
close_reason: "Fixed in PR #17 (commits 251bd00, b8491a9, ec48dde; head df4b92e, CI 11/11 green, run 50532695681); follow-ups strif-19cv, strif-3gkl, strif-nxqg, strif-mmw8; release plan strif-ej56. Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780449"
resolution: null
duplicate_of: null
---
PR #17 finding K6 (Medium) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425328077
Location: README.md:361-429; docs/mkdir-lock-reference.md:267-302; src/strif/mkdir_lock.py:1877-1894
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
