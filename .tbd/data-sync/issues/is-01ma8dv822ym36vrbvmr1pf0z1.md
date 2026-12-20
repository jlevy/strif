---
type: is
id: is-01ma8dv822ym36vrbvmr1pf0z1
title: "metaproc: prove an earlier boot only from the initial PID namespace, as strif #17 review M (M1)"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma83m0dv6mxq1dqex94rmny7
hold: null
hold_until: null
created_at: 2026-12-20T00:32:53.314Z
updated_at: 2026-12-20T00:33:10.705Z
started_at: 2026-12-20T00:33:01.094Z
closed_at: 2026-12-20T00:33:10.705Z
close_reason: "Fixed on jlevy/metaproc#137 (113834e1, d9c1ed05, d1a76a05) and #138 (c67c0948); updated E disposition https://github.com/jlevy/metaproc/pull/137#issuecomment-7877465042"
resolution: null
duplicate_of: null
---
Coordinator direction after strif #17 review M finding M1: apply strif rule 6.2's initial-PID-namespace condition to metaproc's process_liveness earlier-boot rule (#137) and to #138's mkdir_lock.py copy, keep the lease stale-heartbeat guard, mirror 'Containers never reclaim across a reboot' in the docs, and update the E1/E2 dispositions with the strif spec link.
