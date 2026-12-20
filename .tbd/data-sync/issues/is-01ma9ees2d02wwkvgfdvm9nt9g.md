---
type: is
id: is-01ma9ees2d02wwkvgfdvm9nt9g
title: "metaproc PR #141 A3 (Medium): the one-liveness-scope contract test compares fields, not verdicts"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
created_at: 2026-12-20T10:02:47.757Z
updated_at: 2026-12-20T10:02:47.757Z
---
Review A (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6429533174). tests/test_mkdir_lock.py:57-70. Add a table-driven parity test: strif.dir_lock._probe_owner_liveness vs probe_process_liveness on the same owner records (boot-id shapes, generic hosts, pidns/timens, zombie leader, PID reuse, hidepid-like EPERM).
