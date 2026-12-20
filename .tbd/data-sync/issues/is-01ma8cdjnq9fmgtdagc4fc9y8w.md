---
type: is
id: is-01ma8cdjnq9fmgtdagc4fc9y8w
title: "tbd PR #387 C6 (Medium): kernel-lock preconditions omit one lock call per file and fork/inherited-descriptor rules"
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
created_at: 2026-12-20T00:07:56.854Z
updated_at: 2026-12-20T00:41:04.238Z
started_at: 2026-12-20T00:12:08.563Z
closed_at: 2026-12-20T00:41:04.238Z
close_reason: Fixed on jlevy/tbd#387 in f38c1d9a and a370ed33 (head a370ed333c16b81c2733d49a4aada5e73a4c2972, CI run 50559292725 green); disposition reply https://github.com/jlevy/tbd/pull/387#issuecomment-7877644129. C2's pre-merge check at strif v4.0.0 is tracked in strif-ly2c.
resolution: null
duplicate_of: null
---
Severity Medium. Guideline :26-27, :67, :73-74, :225-236, :340-343. Fix: every contender uses the same lock call; sixth precondition on descriptors in child processes; qualify 'whenever its holder dies'. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
