---
type: is
id: is-01ma9eevc6w4pa79qan5bydbxv
title: "metaproc PR #141 A5 (Medium): the resume daemon's three new lock branches have no tests"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
created_at: 2026-12-20T10:02:50.118Z
updated_at: 2026-12-20T10:02:50.118Z
---
Review A (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6429533174). src/metaproc/commands/resume_daemon.py:160-163 (removed run skipped, .state not recreated), :246-257 (release OSError logs token-bound command), :258-266 (lost lock warning).
