---
type: is
id: is-01ma8cdjnq9fmgtdagc4fc9y8w
title: "tbd PR #387 C6 (Medium): kernel-lock preconditions omit one lock call per file and fork/inherited-descriptor rules"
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
created_at: 2026-12-20T00:07:56.854Z
updated_at: 2026-12-20T00:12:08.563Z
started_at: 2026-12-20T00:12:08.563Z
---
Severity Medium. Guideline :26-27, :67, :73-74, :225-236, :340-343. Fix: every contender uses the same lock call; sixth precondition on descriptors in child processes; qualify 'whenever its holder dies'. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
