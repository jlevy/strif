---
type: is
id: is-01m9xx9afzvrbk8th57t1d4j3a
title: "PR #18 I4: Check for leaked staging files inside EXDEV race loop on Windows"
kind: bug
status: closed
priority: 3
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9xx952x61e9f3twkq65jcch
hold: null
hold_until: null
review: null
created_at: 2026-12-15T22:31:04.431Z
updated_at: 2026-12-15T22:40:15.585Z
started_at: 2026-12-15T22:31:06.758Z
closed_at: 2026-12-15T22:40:15.585Z
close_reason: "Fixed at f4f98ae (CI 11/11 green: https://github.com/jlevy/strif/actions/runs/49665254620)."
resolution: null
duplicate_of: null
---
PR #18 · Review I (https://github.com/jlevy/strif/pull/18#pullrequestreview-6352539535)
Severity: Low
Location: tests/test_files.py:973

Check for leaked staging files inside EXDEV race loop on Windows
