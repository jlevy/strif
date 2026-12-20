---
type: is
id: is-01ma8cdh9g26zve878bfjs7cd9
title: "tbd PR #387 C4 (Medium): lockfile.ts row dropped its PID-namespace caveat and understates what it lacks"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma84svbvvvs2ng7hc5vsr3fr
hold: null
hold_until: null
created_at: 2026-12-20T00:07:55.440Z
updated_at: 2026-12-20T00:41:04.235Z
started_at: 2026-12-20T00:12:07.311Z
closed_at: 2026-12-20T00:41:04.235Z
close_reason: Fixed on jlevy/tbd#387 in f38c1d9a and a370ed33 (head a370ed333c16b81c2733d49a4aada5e73a4c2972, CI run 50559292725 green); disposition reply https://github.com/jlevy/tbd/pull/387#issuecomment-7877644129. C2's pre-merge check at strif v4.0.0 is tracked in strif-ly2c.
resolution: null
duplicate_of: null
---
Severity Medium. Guideline :330; brief :419-430, :627. Fix: say it lacks the identity fields of property 2 and properties 3 to 5; restore '(shared PID namespace)'. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
