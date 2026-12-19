---
type: is
id: is-01ma7ztdcj20v7pmddde5pxjda
title: "metaproc PR #137 D2: records from a previous boot or PID namespace are never reclaimed; host slots leak after reboot and pool host-slots reports them alive"
kind: bug
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
hold: null
hold_until: null
created_at: 2026-12-19T20:27:45.938Z
updated_at: 2026-12-19T21:33:12.484Z
started_at: 2026-12-19T20:28:04.425Z
closed_at: 2026-12-19T21:33:12.484Z
close_reason: "Review D on jlevy/metaproc#137 addressed: D1-D5 and D7 fixed in 694f02e and 5a73872 (head 5a738724), D6 fixed by #138's single-rename slot publish. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7874982466. CI run 50539642205 4/4 green."
resolution: null
duplicate_of: null
---
High. jlevy/metaproc PR #137 review D (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426149392). process_liveness.py:256-268; host_admission.py:934-943,1026-1027,121-124; commands/pool.py:409-413; docs/arch-runpool.md:453-454. main reclaimed such slots. Same issue as PR #138 review C finding C1.
