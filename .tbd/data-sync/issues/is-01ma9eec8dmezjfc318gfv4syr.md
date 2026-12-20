---
type: is
id: is-01ma9eec8dmezjfc318gfv4syr
title: "metaproc PR #138 E1 (Low): acquire() retries pending releases only once, before it waits"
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
created_at: 2026-12-20T10:02:34.637Z
updated_at: 2026-12-20T11:01:59.327Z
started_at: 2026-12-20T10:17:46.055Z
closed_at: 2026-12-20T11:01:59.327Z
close_reason: "Fixed on metaproc #138 in f82952b3, merged up at e693b330. E1: acquire() retries pending releases before every scan, RunPool keeps failed releases on the gate, and the scalar path hands them to the new gate. E2: a vanished stage is not deferred after its rebuild commits, and the retry log line no longer claims a release. Tests failed before the fix. Dispositions: https://github.com/jlevy/metaproc/pull/138#issuecomment-7885419078. CI 4/4 green at f82952b3 (run 50613670605) and e693b330 (run 50614670202)."
resolution: null
duplicate_of: null
---
Review E (https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6429488500). runpool/host_admission.py:1665-1666, :1683-1710; runpool/scalar_admission.py:79-85, :144-153; runpool/pool.py:1653, :1725-1740. A fault that outlasts the single retry costs the whole acquire timeout. Fix: retry inside the poll loop (scalar path too); test eio_left=3.
