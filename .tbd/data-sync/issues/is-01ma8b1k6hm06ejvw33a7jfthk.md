---
type: is
id: is-01ma8b1k6hm06ejvw33a7jfthk
title: "PR #17 M3: durability sentences promise more than the flush delivers"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma8aq0k58vjqh167enj6q83q
hold: null
hold_until: null
created_at: 2026-12-19T23:43:55.601Z
updated_at: 2026-12-20T00:05:01.052Z
started_at: 2026-12-19T23:44:02.523Z
closed_at: 2026-12-20T00:05:01.052Z
close_reason: Fixed in d4dd247 and 45d9e49 (head 45d9e49962e0a7f39d0ad92bc5e44c4191ce61b1); dispositions https://github.com/jlevy/strif/pull/17#issuecomment-7877127987; CI run 50556707984 11/11 green
resolution: null
duplicate_of: null
---
Low. README.md:481-483; docs/mkdir-lock-reference.md:386-391; src/strif/dir_lock.py:2081-2090. Review: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427036297. macOS fsync, tolerated fsync errors, conditional reclaim.
