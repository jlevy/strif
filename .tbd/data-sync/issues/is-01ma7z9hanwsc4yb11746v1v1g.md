---
type: is
id: is-01ma7z9hanwsc4yb11746v1v1g
title: "tbd PR #387 B12 (Suggestion): add a fork rule for lock handles"
kind: bug
status: closed
priority: 4
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:32.917Z
updated_at: 2026-12-19T20:58:11.360Z
started_at: 2026-12-19T20:18:56.228Z
closed_at: 2026-12-19T20:58:11.360Z
close_reason: "Fixed on jlevy/tbd PR #387 in b6457c2c (guideline, secondary docs, skill copies) and 0f30ad44 (research brief); CI 11/11 green at 0f30ad44 (Actions run 50537338099 + DeepSource: Secrets). Disposition reply: https://github.com/jlevy/tbd/pull/387#issuecomment-7874581079. B2's lockfile.ts gap stays open as strif-qpfi."
resolution: null
duplicate_of: null
---
Review B suggestion B12, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Guideline :208-212. Add: a handle inherited across fork() must not release or clean up the parent's lock (Git tempfile.c owner == getpid()).
