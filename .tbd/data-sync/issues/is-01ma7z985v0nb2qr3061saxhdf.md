---
type: is
id: is-01ma7z985v0nb2qr3061saxhdf
title: "tbd PR #387 B2 (High): new default lock has no released conforming implementation"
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
created_at: 2026-12-19T20:18:23.546Z
updated_at: 2026-12-19T20:18:48.310Z
started_at: 2026-12-19T20:18:48.309Z
---
Review B finding B2, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity High. Guideline :47-53, :143-145, :357, :361; brief :13-16, :175-177; PR description items 1 and 6. Chosen fix option 1: cite strif 4.0.0 or later (mkdir_lock, mkdir_lock/v1.0 spec) in this PR; say lockfile.ts row does not meet the invariants (release target, guards, FIFO/reparse refusal) and track the gap; say what to do when no conforming implementation exists.
