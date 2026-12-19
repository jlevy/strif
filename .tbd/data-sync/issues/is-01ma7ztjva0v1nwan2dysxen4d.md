---
type: is
id: is-01ma7ztjva0v1nwan2dysxen4d
title: "metaproc PR #138 C2: liveness compares wall-clock create_time; clock step makes live owners look dead (stack-level, owned by #137; same as #137 D1)"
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
created_at: 2026-12-19T20:27:51.530Z
updated_at: 2026-12-19T21:33:13.190Z
started_at: 2026-12-19T20:28:09.755Z
closed_at: 2026-12-19T21:33:13.190Z
close_reason: "Review C on jlevy/metaproc#138 addressed: C1 and C2 fixed on #137 (694f02e, 5a73872) and merged in 01e03014/feb4c415; C3-C11 fixed in b6aad2fd. Dispositions: https://github.com/jlevy/metaproc/pull/138#issuecomment-7875034578. CI run 50541593513 4/4 green."
resolution: null
duplicate_of: null
---
High, stack-level, owning layer #137. jlevy/metaproc PR #138 review C (https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6426023484). process_liveness.py:168-175,190-218. Fixed with #137 D1.
