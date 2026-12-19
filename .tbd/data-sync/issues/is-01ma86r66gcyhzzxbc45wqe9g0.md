---
type: is
id: is-01ma86r66gcyhzzxbc45wqe9g0
title: "metaproc PR #137 E3: start ticks compared across time namespaces; a live owner looks like a reused PID"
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
created_at: 2026-12-19T22:28:53.072Z
updated_at: 2026-12-19T22:59:16.735Z
started_at: 2026-12-19T22:29:16.648Z
closed_at: 2026-12-19T22:59:16.735Z
close_reason: Fixed on jlevy/metaproc#137 (head 5f99c0ba); disposition https://github.com/jlevy/metaproc/pull/137#issuecomment-7876269113
resolution: null
duplicate_of: null
---
Low. process_liveness.py:311-326, :422-428; commands/kill.py:147-166. Fix: record timens, unknown on mismatch. Same issue as #138 D1. Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
