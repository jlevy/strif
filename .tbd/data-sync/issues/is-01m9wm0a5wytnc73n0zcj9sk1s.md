---
type: is
id: is-01m9wm0a5wytnc73n0zcj9sk1s
title: "PR #18 G1: Interrupt right after commit makes rollback delete old destination"
kind: bug
status: closed
priority: 0
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01m9wm09as1ctrsyynxdx8dr8t
hold: null
hold_until: null
review: null
created_at: 2026-12-15T10:29:37.584Z
updated_at: 2026-12-15T11:17:23.001Z
started_at: 2026-12-15T10:29:38.881Z
closed_at: 2026-12-15T11:17:23.001Z
close_reason: Fixed at d3df680 (CI run 49526446592, publish rehearsal 49526612648).
resolution: null
duplicate_of: null
---
PR #18 · Review G (https://github.com/jlevy/strif/pull/18#pullrequestreview-6343882827)
Severity: Blocker
Location: src/strif/strif.py:1208

Interrupt right after commit makes rollback delete old destination
