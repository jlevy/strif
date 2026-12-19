---
type: is
id: is-01ma7wawm66zes4r9m1v4prrj8
title: "PR #17 K4: release_mkdir_lock(path) without a token force-breaks any holder"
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
created_at: 2026-12-19T19:26:51.526Z
updated_at: 2026-12-19T20:01:56.475Z
started_at: 2026-12-19T20:01:48.181Z
closed_at: 2026-12-19T20:01:56.475Z
close_reason: "Fixed in PR #17 (commits 251bd00, b8491a9, ec48dde; head df4b92e, CI 11/11 green, run 50532695681); follow-ups strif-19cv, strif-3gkl, strif-nxqg, strif-mmw8; release plan strif-ej56. Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780449"
resolution: null
duplicate_of: null
---
PR #17 finding K4 (Medium) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425328077
Location: src/strif/mkdir_lock.py:2145-2151,2205,609-611; README.md:383-389
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
