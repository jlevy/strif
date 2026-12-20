---
type: is
id: is-01ma8cdm7qvmanp5a14wh7pt3b
title: "tbd PR #387 C8 (Low): shared-group alternative leaves out umask 002"
kind: bug
status: in_progress
priority: 3
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma84svbvvvs2ng7hc5vsr3fr
hold: null
hold_until: null
created_at: 2026-12-20T00:07:58.455Z
updated_at: 2026-12-20T00:12:09.975Z
started_at: 2026-12-20T00:12:09.974Z
---
Severity Low. Guideline :80-82; brief :332-333, :630. Fix: add 'with umask 002' or point to the specification. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
