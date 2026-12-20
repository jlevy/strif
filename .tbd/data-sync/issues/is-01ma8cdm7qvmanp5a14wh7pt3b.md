---
type: is
id: is-01ma8cdm7qvmanp5a14wh7pt3b
title: "tbd PR #387 C8 (Low): shared-group alternative leaves out umask 002"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma84svbvvvs2ng7hc5vsr3fr
hold: null
hold_until: null
created_at: 2026-12-20T00:07:58.455Z
updated_at: 2026-12-20T00:41:04.241Z
started_at: 2026-12-20T00:12:09.974Z
closed_at: 2026-12-20T00:41:04.241Z
close_reason: Fixed on jlevy/tbd#387 in f38c1d9a and a370ed33 (head a370ed333c16b81c2733d49a4aada5e73a4c2972, CI run 50559292725 green); disposition reply https://github.com/jlevy/tbd/pull/387#issuecomment-7877644129. C2's pre-merge check at strif v4.0.0 is tracked in strif-ly2c.
resolution: null
duplicate_of: null
---
Severity Low. Guideline :80-82; brief :332-333, :630. Fix: add 'with umask 002' or point to the specification. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
