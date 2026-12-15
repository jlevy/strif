---
type: is
id: is-01m9wky6mev1d6b8xv719g4rbm
title: "PR #18 D4: Distinct converted fields make template validation quadratic"
kind: bug
status: closed
priority: 2
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01m9wky0x69n2c8n2j24hkxx2v
hold: null
hold_until: null
review: null
created_at: 2026-12-15T10:28:28.427Z
updated_at: 2026-12-15T11:17:13.098Z
started_at: 2026-12-15T10:28:29.876Z
closed_at: 2026-12-15T11:17:13.098Z
close_reason: Fixed at d3df680 (CI run 49526446592, publish rehearsal 49526612648).
resolution: null
duplicate_of: null
---
PR #18 · Review D (https://github.com/jlevy/strif/pull/18#pullrequestreview-6343256244)
Severity: Medium
Location: src/strif/string_template.py:320

Distinct converted fields make template validation quadratic
