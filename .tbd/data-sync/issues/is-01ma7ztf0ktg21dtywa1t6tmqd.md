---
type: is
id: is-01ma7ztf0ktg21dtywa1t6tmqd
title: "metaproc PR #137 D4: error in final release_lease turns a completed run into a failure"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
hold: null
hold_until: null
created_at: 2026-12-19T20:27:47.603Z
updated_at: 2026-12-19T21:33:12.488Z
started_at: 2026-12-19T20:28:05.950Z
closed_at: 2026-12-19T21:33:12.488Z
close_reason: "Review D on jlevy/metaproc#137 addressed: D1-D5 and D7 fixed in 694f02e and 5a73872 (head 5a738724), D6 fixed by #138's single-rename slot publish. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7874982466. CI run 50539642205 4/4 green."
resolution: null
duplicate_of: null
---
Low. jlevy/metaproc PR #137 review D (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426149392). commands/run_process.py:8175-8177; io/orchestrator_lease.py:448-459.
