---
type: is
id: is-01ma86r8xgfeac5vs0avp6805k
title: "metaproc PR #137 E7: raw machine id / macOS hardware UUID written into run and lock directories"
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
created_at: 2026-12-19T22:28:55.856Z
updated_at: 2026-12-19T22:29:19.336Z
started_at: 2026-12-19T22:29:19.336Z
---
Low. process_liveness.py:164-177, :401; written at orchestrator_lease.py:412, host_admission.py:849, mkdir_lock.py:247. Fix: store HMAC-SHA256 derived id (strif derivation). Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
