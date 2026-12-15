---
type: is
id: is-01m9wm0brcaem5dex33g9enbgc
title: "PR #18 G2: Windows junction in cross-volume directory move gets its target emptied"
kind: bug
status: closed
priority: 1
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01m9wm09as1ctrsyynxdx8dr8t
hold: null
hold_until: null
review: null
created_at: 2026-12-15T10:29:39.211Z
updated_at: 2026-12-15T11:17:23.269Z
started_at: 2026-12-15T10:29:40.896Z
closed_at: 2026-12-15T11:17:23.269Z
close_reason: Fixed at d3df680 (CI run 49526446592, publish rehearsal 49526612648).
resolution: null
duplicate_of: null
---
PR #18 · Review G (https://github.com/jlevy/strif/pull/18#pullrequestreview-6343882827)
Severity: High
Location: src/strif/strif.py:1287

Windows junction in cross-volume directory move gets its target emptied
