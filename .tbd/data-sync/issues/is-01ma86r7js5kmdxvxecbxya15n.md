---
type: is
id: is-01ma86r7js5kmdxvxecbxya15n
title: "metaproc PR #137 E5: metaproc kill signals a process the record cannot describe (identity None)"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma83m0dv6mxq1dqex94rmny7
hold: null
hold_until: null
created_at: 2026-12-19T22:28:54.489Z
updated_at: 2026-12-19T22:59:16.738Z
started_at: 2026-12-19T22:29:18.014Z
closed_at: 2026-12-19T22:59:16.738Z
close_reason: Fixed on jlevy/metaproc#137 (head 5f99c0ba); disposition https://github.com/jlevy/metaproc/pull/137#issuecomment-7876269113
resolution: null
duplicate_of: null
---
Low. commands/kill.py:147-169; process_liveness.py:414-417, :428. Fix: signal only on verified identity; otherwise require --force. Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
