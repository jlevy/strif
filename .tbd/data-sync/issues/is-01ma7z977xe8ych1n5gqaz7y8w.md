---
type: is
id: is-01ma7z977xe8ych1n5gqaz7y8w
title: "tbd PR #387 B1 (High): kernel-lock rule is universal but evidence supports a path-control rule; replacement costs missing"
kind: bug
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:22.589Z
updated_at: 2026-12-19T20:58:11.323Z
started_at: 2026-12-19T20:18:47.503Z
closed_at: 2026-12-19T20:58:11.323Z
close_reason: "Fixed on jlevy/tbd PR #387 in b6457c2c (guideline, secondary docs, skill copies) and 0f30ad44 (research brief); CI 11/11 green at 0f30ad44 (Actions run 50537338099 + DeepSource: Secrets). Disposition reply: https://github.com/jlevy/tbd/pull/387#issuecomment-7874581079. B2's lockfile.ts gap stays open as strif-qpfi."
resolution: null
duplicate_of: null
---
Review B finding B1, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity High. Files at 91add08: guideline packages/tbd/docs/guidelines/file-locking-and-concurrency-guidelines.md :18-22, :58-62, :72, :214-252, :367-371; brief docs/project/research/current/research-2026-12-13-file-locking-and-concurrency.md :165-179, :475-482 (contrast :127-129, :415-417, :505-514). Fix: state rule by who controls the path; put tradeoff in both directions (kernel releases on any death; portable recovers only same host/boot/pidns, same user, ~1 ms); move TMPDIR/cleaner hazards to a rule for every lock path; drop bind-mount example; reword quick-scan item; restore brief answer to Question 2 and reconcile Key Insight 1 with the matrix.
