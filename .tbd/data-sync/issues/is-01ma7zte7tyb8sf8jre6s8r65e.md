---
type: is
id: is-01ma7zte7tyb8sf8jre6s8r65e
title: "metaproc PR #137 D3: displaced orchestrator still rewrites pool and process status after detecting lease loss (C5 fix order)"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
hold: null
hold_until: null
created_at: 2026-12-19T20:27:46.810Z
updated_at: 2026-12-19T21:33:12.486Z
started_at: 2026-12-19T20:28:05.166Z
closed_at: 2026-12-19T21:33:12.486Z
close_reason: "Review D on jlevy/metaproc#137 addressed: D1-D5 and D7 fixed in 694f02e and 5a73872 (head 5a738724), D6 fixed by #138's single-rename slot publish. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7874982466. CI run 50539642205 4/4 green."
resolution: null
duplicate_of: null
---
Medium. jlevy/metaproc PR #137 review D (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426149392). commands/run_process.py:8057-8059,8082,6878-6895; runpool/pool.py:1263,1373-1374,1515,2592-2594. Fix: mute before cancelling.
