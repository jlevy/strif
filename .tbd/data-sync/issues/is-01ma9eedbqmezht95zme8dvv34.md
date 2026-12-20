---
type: is
id: is-01ma9eedbqmezht95zme8dvv34
title: "metaproc PR #138 E2 (Low): a vanished stage is deferred after its rebuild commits (false WARNING and INFO)"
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
created_at: 2026-12-20T10:02:35.767Z
updated_at: 2026-12-20T11:01:59.333Z
started_at: 2026-12-20T10:17:47.000Z
closed_at: 2026-12-20T11:01:59.333Z
close_reason: "Fixed on metaproc #138 in f82952b3, merged up at e693b330. E1: acquire() retries pending releases before every scan, RunPool keeps failed releases on the gate, and the scalar path hands them to the new gate. E2: a vanished stage is not deferred after its rebuild commits, and the retry log line no longer claims a release. Tests failed before the fix. Dispositions: https://github.com/jlevy/metaproc/pull/138#issuecomment-7885419078. CI 4/4 green at f82952b3 (run 50613670605) and e693b330 (run 50614670202)."
resolution: null
duplicate_of: null
---
Review E (https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6429488500). runpool/host_admission.py:2099, :2114-2130, :2204-2206, :1643-1644, :1739-1754. Fix: clear earlier_stages when the rebuilt stage commits; log 'Released on retry' only when release removed the slot; test.
