---
type: is
id: is-01ma7z977xe8ych1n5gqaz7y8w
title: "tbd PR #387 B1 (High): kernel-lock rule is universal but evidence supports a path-control rule; replacement costs missing"
kind: bug
status: in_progress
priority: 1
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:22.589Z
updated_at: 2026-12-19T20:18:47.504Z
started_at: 2026-12-19T20:18:47.503Z
---
Review B finding B1, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity High. Files at 91add08: guideline packages/tbd/docs/guidelines/file-locking-and-concurrency-guidelines.md :18-22, :58-62, :72, :214-252, :367-371; brief docs/project/research/current/research-2026-12-13-file-locking-and-concurrency.md :165-179, :475-482 (contrast :127-129, :415-417, :505-514). Fix: state rule by who controls the path; put tradeoff in both directions (kernel releases on any death; portable recovers only same host/boot/pidns, same user, ~1 ms); move TMPDIR/cleaner hazards to a rule for every lock path; drop bind-mount example; reword quick-scan item; restore brief answer to Question 2 and reconcile Key Insight 1 with the matrix.
