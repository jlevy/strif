---
type: is
id: is-01ma7z9bwyzsdvkwq2pk2yff3v
title: "tbd PR #387 B6 (Low): Invariant 5 fail-loud rule misclassifies staged-rename contention (ENOTEMPTY, EACCES/EPERM after inspection)"
kind: bug
status: in_progress
priority: 3
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:27.358Z
updated_at: 2026-12-19T20:18:51.462Z
started_at: 2026-12-19T20:18:51.461Z
---
Review B finding B6, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity Low. Guideline :205-207. Fix: treat only the protocol's documented contention results as contention; fail loud on everything else; give the list as an example.
