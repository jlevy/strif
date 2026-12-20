---
type: is
id: is-01ma8b1pehsjj8dqhmdqjmx3xt
title: "PR #17 M8: reserved .locktmp name check is case-sensitive"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma8aq0k58vjqh167enj6q83q
hold: null
hold_until: null
created_at: 2026-12-19T23:43:58.929Z
updated_at: 2026-12-20T00:05:01.059Z
started_at: 2026-12-19T23:44:05.940Z
closed_at: 2026-12-20T00:05:01.059Z
close_reason: Fixed in d4dd247 and 45d9e49 (head 45d9e49962e0a7f39d0ad92bc5e44c4191ce61b1); dispositions https://github.com/jlevy/strif/pull/17#issuecomment-7877127987; CI run 50556707984 11/11 green
resolution: null
duplicate_of: null
---
Low suggestion. src/strif/dir_lock.py:1347. Review: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427036297.
