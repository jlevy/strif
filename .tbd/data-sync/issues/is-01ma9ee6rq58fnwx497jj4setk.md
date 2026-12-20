---
type: is
id: is-01ma9ee6rq58fnwx497jj4setk
title: "metaproc PR #137 F1 (Medium): kill reports unverified_owner, exits 1 and keeps the lease when the orchestrator already exited"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
hold: null
hold_until: null
created_at: 2026-12-20T10:02:29.015Z
updated_at: 2026-12-20T10:03:29.968Z
started_at: 2026-12-20T10:03:29.967Z
---
Review F (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6429506025). src/metaproc/commands/kill.py:149-182, io/process_liveness.py:605-622. Regression from b84e5951 (E5 fix): require_evidence returns None when no process has the PID. Fix: check whether any process has the PID before unverified_owner; report already_exited and clear the lease by token. Test + operator-reference clause.
