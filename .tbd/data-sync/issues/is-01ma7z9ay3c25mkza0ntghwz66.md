---
type: is
id: is-01ma7z9ay3c25mkza0ntghwz66
title: "tbd PR #387 B5 (Medium): fstat==lstat re-verification does not stop two flock holders when the lock file is unlinked during a hold"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:26.370Z
updated_at: 2026-12-19T20:58:11.343Z
started_at: 2026-12-19T20:18:50.689Z
closed_at: 2026-12-19T20:58:11.343Z
close_reason: "Fixed on jlevy/tbd PR #387 in b6457c2c (guideline, secondary docs, skill copies) and 0f30ad44 (research brief); CI 11/11 green at 0f30ad44 (Actions run 50537338099 + DeepSource: Secrets). Disposition reply: https://github.com/jlevy/tbd/pull/387#issuecomment-7874581079. B2's lockfile.ts gap stays open as strif-qpfi."
resolution: null
duplicate_of: null
---
Review B finding B5, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity Medium. Guideline :72, :236-240, :250-252, :369-371; brief :173-175. Fix: precondition becomes 'nothing unlinks or replaces the lock file while any contender may hold or wait' (no unlink on release, no age-swept directory); keep re-verification as waiter defence, not sufficient alone.
