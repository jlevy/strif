---
type: is
id: is-01ma7ztdcj20v7pmddde5pxjda
title: "metaproc PR #137 D2: records from a previous boot or PID namespace are never reclaimed; host slots leak after reboot and pool host-slots reports them alive"
kind: bug
status: in_progress
priority: 1
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
hold: null
hold_until: null
created_at: 2026-12-19T20:27:45.938Z
updated_at: 2026-12-19T20:28:04.425Z
started_at: 2026-12-19T20:28:04.425Z
---
High. jlevy/metaproc PR #137 review D (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426149392). process_liveness.py:256-268; host_admission.py:934-943,1026-1027,121-124; commands/pool.py:409-413; docs/arch-runpool.md:453-454. main reclaimed such slots. Same issue as PR #138 review C finding C1.
