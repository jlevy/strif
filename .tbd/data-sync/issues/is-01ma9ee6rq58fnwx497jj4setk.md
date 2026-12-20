---
type: is
id: is-01ma9ee6rq58fnwx497jj4setk
title: "metaproc PR #137 F1 (Medium): kill reports unverified_owner, exits 1 and keeps the lease when the orchestrator already exited"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
hold: null
hold_until: null
created_at: 2026-12-20T10:02:29.015Z
updated_at: 2026-12-20T11:01:58.342Z
started_at: 2026-12-20T10:03:29.967Z
closed_at: 2026-12-20T11:01:58.342Z
close_reason: "Fixed on metaproc #137, now at af07a7d1: F1 in 1532ce75; F2 and A2 (zombie leader) in 96c243a4; F3 and F4 in db5b4659; the CI flake in af07a7d1. Each fix has a regression test that failed before it. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7885418917 (A2 also at https://github.com/jlevy/metaproc/pull/141#issuecomment-7885419247). CI 4/4 green at af07a7d1 (run 50614212073)."
resolution: null
duplicate_of: null
---
Review F (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6429506025). src/metaproc/commands/kill.py:149-182, io/process_liveness.py:605-622. Regression from b84e5951 (E5 fix): require_evidence returns None when no process has the PID. Fix: check whether any process has the PID before unverified_owner; report already_exited and clear the lease by token. Test + operator-reference clause.
