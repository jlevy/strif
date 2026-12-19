---
type: is
id: is-01ma7z985v0nb2qr3061saxhdf
title: "tbd PR #387 B2 (High): new default lock has no released conforming implementation"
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
created_at: 2026-12-19T20:18:23.546Z
updated_at: 2026-12-19T20:58:11.333Z
started_at: 2026-12-19T20:18:48.309Z
closed_at: 2026-12-19T20:58:11.333Z
close_reason: "Fixed on jlevy/tbd PR #387 in b6457c2c (guideline, secondary docs, skill copies) and 0f30ad44 (research brief); CI 11/11 green at 0f30ad44 (Actions run 50537338099 + DeepSource: Secrets). Disposition reply: https://github.com/jlevy/tbd/pull/387#issuecomment-7874581079. B2's lockfile.ts gap stays open as strif-qpfi."
resolution: null
duplicate_of: null
---
Review B finding B2, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity High. Guideline :47-53, :143-145, :357, :361; brief :13-16, :175-177; PR description items 1 and 6. Chosen fix option 1: cite strif 4.0.0 or later (mkdir_lock, mkdir_lock/v1.0 spec) in this PR; say lockfile.ts row does not meet the invariants (release target, guards, FIFO/reparse refusal) and track the gap; say what to do when no conforming implementation exists.
