---
type: is
id: is-01ma8cdh9g26zve878bfjs7cd9
title: "tbd PR #387 C4 (Medium): lockfile.ts row dropped its PID-namespace caveat and understates what it lacks"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma84svbvvvs2ng7hc5vsr3fr
hold: null
hold_until: null
created_at: 2026-12-20T00:07:55.440Z
updated_at: 2026-12-20T00:12:07.311Z
started_at: 2026-12-20T00:12:07.311Z
---
Severity Medium. Guideline :330; brief :419-430, :627. Fix: say it lacks the identity fields of property 2 and properties 3 to 5; restore '(shared PID namespace)'. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
