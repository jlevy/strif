---
type: is
id: is-01ma9eec8dmezjfc318gfv4syr
title: "metaproc PR #138 E1 (Low): acquire() retries pending releases only once, before it waits"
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
created_at: 2026-12-20T10:02:34.637Z
updated_at: 2026-12-20T10:17:46.055Z
started_at: 2026-12-20T10:17:46.055Z
---
Review E (https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6429488500). runpool/host_admission.py:1665-1666, :1683-1710; runpool/scalar_admission.py:79-85, :144-153; runpool/pool.py:1653, :1725-1740. A fault that outlasts the single retry costs the whole acquire timeout. Fix: retry inside the poll loop (scalar path too); test eio_left=3.
