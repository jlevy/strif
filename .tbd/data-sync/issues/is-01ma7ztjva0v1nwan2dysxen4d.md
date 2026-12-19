---
type: is
id: is-01ma7ztjva0v1nwan2dysxen4d
title: "metaproc PR #138 C2: liveness compares wall-clock create_time; clock step makes live owners look dead (stack-level, owned by #137; same as #137 D1)"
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
created_at: 2026-12-19T20:27:51.530Z
updated_at: 2026-12-19T20:28:09.755Z
started_at: 2026-12-19T20:28:09.755Z
---
High, stack-level, owning layer #137. jlevy/metaproc PR #138 review C (https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6426023484). process_liveness.py:168-175,190-218. Fixed with #137 D1.
