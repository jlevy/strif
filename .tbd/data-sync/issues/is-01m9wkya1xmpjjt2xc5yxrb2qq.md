---
type: is
id: is-01m9wkya1xmpjjt2xc5yxrb2qq
title: "PR #18 E1: __setstate__ re-runs subclass __post_init__ on copy and unpickle"
kind: bug
status: closed
priority: 1
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01m9wky92btfabmy3mwq6bms1m
hold: null
hold_until: null
review: null
created_at: 2026-12-15T10:28:31.932Z
updated_at: 2026-12-15T11:17:13.643Z
started_at: 2026-12-15T10:28:33.382Z
closed_at: 2026-12-15T11:17:13.643Z
close_reason: Fixed at d3df680 (CI run 49526446592, publish rehearsal 49526612648).
resolution: null
duplicate_of: null
---
PR #18 · Review E (https://github.com/jlevy/strif/pull/18#pullrequestreview-6343750216)
Severity: High
Location: src/strif/string_template.py:181

__setstate__ re-runs subclass __post_init__ on copy and unpickle
