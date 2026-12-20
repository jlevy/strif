---
type: is
id: is-01ma8etc271h7crbhbzrfwd9q1
title: "metaproc: mirror strif review N rule tightenings (N1 exact boot id must be canonical UUID shape; N5 '(none)' generic host and non-empty host) in process_liveness and io/mkdir_lock"
kind: task
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khgpm88zctqnbqxw4fcny
hold: null
hold_until: null
created_at: 2026-12-20T00:49:53.223Z
updated_at: 2026-12-20T11:02:00.258Z
started_at: 2026-12-20T10:03:35.840Z
closed_at: 2026-12-20T11:02:00.257Z
close_reason: "strif 462e2b2's N1 (exact boot ids must be canonical: Linux lower-case, macOS upper-case UUID) and N5 ((none) is generic; an empty host never qualifies) are mirrored in metaproc process_liveness.py (#137, 96c243a4) and io/mkdir_lock.py (#138, 6ad12fd6). #141 pins strif at 462e2b2 (69e10db1), and its parity test tests/test_liveness_parity.py (243dff4d) asserts equal verdicts for these cases."
resolution: null
duplicate_of: null
---
