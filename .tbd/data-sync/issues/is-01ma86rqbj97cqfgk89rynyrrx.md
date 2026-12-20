---
type: is
id: is-01ma86rqbj97cqfgk89rynyrrx
title: "metaproc PR #138 D7: failed host-slot release not retried (pool.py:1706, scalar path) or retry untested"
kind: bug
status: closed
priority: 4
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma83m0dv6mxq1dqex94rmny7
hold: null
hold_until: null
created_at: 2026-12-19T22:29:10.642Z
updated_at: 2026-12-19T23:55:39.937Z
started_at: 2026-12-19T23:05:53.414Z
closed_at: 2026-12-19T23:55:39.937Z
close_reason: Fixed on jlevy/metaproc#138 (head 7bccfe01); disposition https://github.com/jlevy/metaproc/pull/138#issuecomment-7877031070
resolution: null
duplicate_of: null
---
Suggestion. pool.py:1706-1709; scalar_admission.py:124-130; tests/test_runpool_pool.py:1353-1406. Review: https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6426751769
