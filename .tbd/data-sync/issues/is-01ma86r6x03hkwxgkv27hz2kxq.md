---
type: is
id: is-01ma86r6x03hkwxgkv27hz2kxq
title: "metaproc PR #137 E4: /proc trusted without checking it belongs to the caller PID namespace"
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
created_at: 2026-12-19T22:28:53.791Z
updated_at: 2026-12-19T22:59:16.737Z
started_at: 2026-12-19T22:29:17.324Z
closed_at: 2026-12-19T22:59:16.737Z
close_reason: Fixed on jlevy/metaproc#137 (head 5f99c0ba); disposition https://github.com/jlevy/metaproc/pull/137#issuecomment-7876269113
resolution: null
duplicate_of: null
---
Low. process_liveness.py:245-251, 311-326, 373-389, 440-457. Fix: NStgid procfs check; foreign procfs records no identity and every probe is unknown. Review: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426769252
