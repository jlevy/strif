---
type: is
id: is-01ma7z9bwyzsdvkwq2pk2yff3v
title: "tbd PR #387 B6 (Low): Invariant 5 fail-loud rule misclassifies staged-rename contention (ENOTEMPTY, EACCES/EPERM after inspection)"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:27.358Z
updated_at: 2026-12-19T20:58:11.344Z
started_at: 2026-12-19T20:18:51.461Z
closed_at: 2026-12-19T20:58:11.344Z
close_reason: "Fixed on jlevy/tbd PR #387 in b6457c2c (guideline, secondary docs, skill copies) and 0f30ad44 (research brief); CI 11/11 green at 0f30ad44 (Actions run 50537338099 + DeepSource: Secrets). Disposition reply: https://github.com/jlevy/tbd/pull/387#issuecomment-7874581079. B2's lockfile.ts gap stays open as strif-qpfi."
resolution: null
duplicate_of: null
---
Review B finding B6, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity Low. Guideline :205-207. Fix: treat only the protocol's documented contention results as contention; fail loud on everything else; give the list as an example.
