---
type: is
id: is-01ma86r88a3d97216qytdmpht8
title: "metaproc PR #137 E6: stale v0.7.0 lease whose PID number is reused is never taken over"
kind: bug
status: in_progress
priority: 3
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma83m0dv6mxq1dqex94rmny7
hold: null
hold_until: null
created_at: 2026-12-19T22:28:55.178Z
updated_at: 2026-12-19T22:29:18.660Z
started_at: 2026-12-19T22:29:18.660Z
---
Low. orchestrator_lease.py:133-156, 192-197, 255-257. Fix: for a lease with no start identity a stale heartbeat wins, as in v0.7.0. Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
