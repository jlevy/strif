---
type: is
id: is-01ma86rppj6yamj6q7jh3nec7k
title: "metaproc PR #138 D6: contention test checker misses a double hold whose first holder is later killed"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma83m0dv6mxq1dqex94rmny7
hold: null
hold_until: null
created_at: 2026-12-19T22:29:09.969Z
updated_at: 2026-12-19T23:55:39.935Z
started_at: 2026-12-19T23:05:53.411Z
closed_at: 2026-12-19T23:55:39.935Z
close_reason: Fixed on jlevy/metaproc#138 (head 7bccfe01); disposition https://github.com/jlevy/metaproc/pull/138#issuecomment-7877031070
resolution: null
duplicate_of: null
---
Low. tests/test_runpool_host_admission.py:2386-2397. Review: https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6426751769
