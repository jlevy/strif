---
type: is
id: is-01ma86r88a3d97216qytdmpht8
title: "metaproc PR #137 E6: stale v0.7.0 lease whose PID number is reused is never taken over"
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
created_at: 2026-12-19T22:28:55.178Z
updated_at: 2026-12-19T22:59:16.739Z
started_at: 2026-12-19T22:29:18.660Z
closed_at: 2026-12-19T22:59:16.739Z
close_reason: Fixed on jlevy/metaproc#137 (head 5f99c0ba); disposition https://github.com/jlevy/metaproc/pull/137#issuecomment-7876269113
resolution: null
duplicate_of: null
---
Low. orchestrator_lease.py:133-156, 192-197, 255-257. Fix: for a lease with no start identity a stale heartbeat wins, as in v0.7.0. Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
