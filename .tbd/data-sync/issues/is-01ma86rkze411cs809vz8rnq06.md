---
type: is
id: is-01ma86rkze411cs809vz8rnq06
title: "metaproc PR #138 D2: commit with unknown outcome strands the slot when the fault outlasts one operation"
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
created_at: 2026-12-19T22:29:07.182Z
updated_at: 2026-12-19T23:55:39.925Z
started_at: 2026-12-19T23:05:53.398Z
closed_at: 2026-12-19T23:55:39.925Z
close_reason: Fixed on jlevy/metaproc#138 (head 7bccfe01); disposition https://github.com/jlevy/metaproc/pull/138#issuecomment-7877031070
resolution: null
duplicate_of: null
---
Low. host_admission.py:2084-2102, :1611-1628, :1989, :1456-1459. Fix: pending-release list on the gate, retried at later acquire() and at RunPool shutdown. Review: https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6426751769
