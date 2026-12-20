---
type: is
id: is-01ma9eedbqmezht95zme8dvv34
title: "metaproc PR #138 E2 (Low): a vanished stage is deferred after its rebuild commits (false WARNING and INFO)"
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
created_at: 2026-12-20T10:02:35.767Z
updated_at: 2026-12-20T10:17:47.000Z
started_at: 2026-12-20T10:17:47.000Z
---
Review E (https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6429488500). runpool/host_admission.py:2099, :2114-2130, :2204-2206, :1643-1644, :1739-1754. Fix: clear earlier_stages when the rebuilt stage commits; log 'Released on retry' only when release removed the slot; test.
