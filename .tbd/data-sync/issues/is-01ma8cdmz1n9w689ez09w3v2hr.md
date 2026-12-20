---
type: is
id: is-01ma8cdmz1n9w689ez09w3v2hr
title: "tbd PR #387 C9 (Low): property 2 says unknown format, spec says unknown major; *.lock/ ignore pattern comes from naming, not format"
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
created_at: 2026-12-20T00:07:59.200Z
updated_at: 2026-12-20T00:41:04.243Z
started_at: 2026-12-20T00:12:10.709Z
closed_at: 2026-12-20T00:41:04.243Z
close_reason: Fixed on jlevy/tbd#387 in f38c1d9a and a370ed33 (head a370ed333c16b81c2733d49a4aada5e73a4c2972, CI run 50559292725 green); disposition reply https://github.com/jlevy/tbd/pull/387#issuecomment-7877644129. C2's pre-merge check at strif v4.0.0 is tracked in strif-ly2c.
resolution: null
duplicate_of: null
---
Severity Low. Guideline :172-173, :203-204. Fix: 'unknown major format'; 'if lock paths are named *.lock, as the specification recommends'. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
