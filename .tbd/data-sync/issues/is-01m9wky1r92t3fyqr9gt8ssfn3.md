---
type: is
id: is-01m9wky1r92t3fyqr9gt8ssfn3
title: "PR #18 D1: Backup rotation can move unrelated file through symlink out of backup"
kind: bug
status: closed
priority: 0
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01m9wky0x69n2c8n2j24hkxx2v
hold: null
hold_until: null
review: null
created_at: 2026-12-15T10:28:23.431Z
updated_at: 2026-12-15T11:17:12.221Z
started_at: 2026-12-15T10:28:24.841Z
closed_at: 2026-12-15T11:17:12.221Z
close_reason: Fixed at d3df680 (CI run 49526446592, publish rehearsal 49526612648).
resolution: null
duplicate_of: null
---
PR #18 · Review D (https://github.com/jlevy/strif/pull/18#pullrequestreview-6343256244)
Severity: Blocker
Location: src/strif/strif.py:1000

Backup rotation can move unrelated file through symlink out of backup
