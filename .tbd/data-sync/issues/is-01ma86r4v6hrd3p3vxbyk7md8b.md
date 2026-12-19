---
type: is
id: is-01ma86r4v6hrd3p3vxbyk7md8b
title: "metaproc PR #137 E1: different boot id + same host/machine id evicts a live lease owner despite a fresh heartbeat"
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
created_at: 2026-12-19T22:28:51.686Z
updated_at: 2026-12-19T22:59:16.729Z
started_at: 2026-12-19T22:29:15.323Z
closed_at: 2026-12-19T22:59:16.729Z
close_reason: Fixed on jlevy/metaproc#137 (head 5f99c0ba); disposition https://github.com/jlevy/metaproc/pull/137#issuecomment-7876269113
resolution: null
duplicate_of: null
---
Medium. src/metaproc/io/process_liveness.py:217-242, :517-522; orchestrator_lease.py:192-197, 255-259; host_admission.py:974-983. Fix: earlier-boot verdict takes a lease only when the heartbeat is also stale (option 1); slots documented. Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
