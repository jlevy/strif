---
type: is
id: is-01ma7zte7tyb8sf8jre6s8r65e
title: "metaproc PR #137 D3: displaced orchestrator still rewrites pool and process status after detecting lease loss (C5 fix order)"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
hold: null
hold_until: null
created_at: 2026-12-19T20:27:46.810Z
updated_at: 2026-12-19T20:28:05.166Z
started_at: 2026-12-19T20:28:05.166Z
---
Medium. jlevy/metaproc PR #137 review D (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426149392). commands/run_process.py:8057-8059,8082,6878-6895; runpool/pool.py:1263,1373-1374,1515,2592-2594. Fix: mute before cancelling.
