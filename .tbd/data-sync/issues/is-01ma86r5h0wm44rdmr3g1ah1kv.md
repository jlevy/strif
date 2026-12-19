---
type: is
id: is-01ma86r5h0wm44rdmr3g1ah1kv
title: "metaproc PR #137 E2: stack has two earlier-boot/liveness rules (process_liveness vs strif dir_lock); make them one"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma83m0dv6mxq1dqex94rmny7
hold: null
hold_until: null
created_at: 2026-12-19T22:28:52.384Z
updated_at: 2026-12-19T22:29:15.977Z
started_at: 2026-12-19T22:29:15.977Z
---
Medium, design, stack-level. process_liveness.py:217-242, :517-522 vs #138 io/mkdir_lock.py:280-291, :475-495 and strif dir_lock.py. Coordinator decision: adopt strif v4.0.0 rule in process_liveness. Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
