---
type: is
id: is-01ma86r8xgfeac5vs0avp6805k
title: "metaproc PR #137 E7: raw machine id / macOS hardware UUID written into run and lock directories"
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
created_at: 2026-12-19T22:28:55.856Z
updated_at: 2026-12-19T22:59:16.741Z
started_at: 2026-12-19T22:29:19.336Z
closed_at: 2026-12-19T22:59:16.741Z
close_reason: Fixed on jlevy/metaproc#137 (head 5f99c0ba); disposition https://github.com/jlevy/metaproc/pull/137#issuecomment-7876269113
resolution: null
duplicate_of: null
---
Low. process_liveness.py:164-177, :401; written at orchestrator_lease.py:412, host_admission.py:849, mkdir_lock.py:247. Fix: store HMAC-SHA256 derived id (strif derivation). Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
