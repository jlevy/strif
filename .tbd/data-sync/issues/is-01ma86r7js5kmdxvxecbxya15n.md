---
type: is
id: is-01ma86r7js5kmdxvxecbxya15n
title: "metaproc PR #137 E5: metaproc kill signals a process the record cannot describe (identity None)"
kind: bug
status: in_progress
priority: 3
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma83m0dv6mxq1dqex94rmny7
hold: null
hold_until: null
created_at: 2026-12-19T22:28:54.489Z
updated_at: 2026-12-19T22:29:18.014Z
started_at: 2026-12-19T22:29:18.014Z
---
Low. commands/kill.py:147-169; process_liveness.py:414-417, :428. Fix: signal only on verified identity; otherwise require --force. Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
