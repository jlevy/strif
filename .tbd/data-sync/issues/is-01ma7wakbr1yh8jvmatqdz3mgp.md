---
type: is
id: is-01ma7wakbr1yh8jvmatqdz3mgp
title: 'PR #17 H2: malformed owner.create_time (string "0", negative) is treated as proof of PID reuse and evicts a live owner'
kind: bug
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
hold: null
hold_until: null
created_at: 2026-12-19T19:26:42.040Z
updated_at: 2026-12-19T20:01:54.872Z
started_at: 2026-12-19T20:01:48.144Z
closed_at: 2026-12-19T20:01:54.872Z
close_reason: "Fixed in PR #17 (commit b8491a9; head df4b92e, CI 11/11 green, run 50532695681). Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780133"
resolution: null
duplicate_of: null
---
PR #17 finding H2 (High) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425090557
Location: src/strif/mkdir_lock.py:575-581
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
