---
type: is
id: is-01ma7ztcjgz1k6w19ba3d2e17p
title: "metaproc PR #137 D1: wall-clock step >=2s makes live local owners look proven dead (psutil create_time)"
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
created_at: 2026-12-19T20:27:45.104Z
updated_at: 2026-12-19T21:33:12.478Z
started_at: 2026-12-19T20:28:03.684Z
closed_at: 2026-12-19T21:33:12.478Z
close_reason: "Review D on jlevy/metaproc#137 addressed: D1-D5 and D7 fixed in 694f02e and 5a73872 (head 5a738724), D6 fixed by #138's single-rename slot publish. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7874982466. CI run 50539642205 4/4 green."
resolution: null
duplicate_of: null
---
High. jlevy/metaproc PR #137 review D (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426149392). src/metaproc/io/process_liveness.py:170-177,209-212; callers orchestrator_lease.py:148-157,193-198,255-259, commands/kill.py:143-162, runpool/host_admission.py:492-501,934-943, io/mkdir_lock.py:615-626. Fix: record clock-independent start identity (Linux /proc/<pid>/stat starttime ticks; macOS raw kernel start time) and compare exactly. Same issue as PR #138 review C finding C2.
