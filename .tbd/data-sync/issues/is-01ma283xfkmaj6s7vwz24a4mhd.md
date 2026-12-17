---
type: is
id: is-01ma283xfkmaj6s7vwz24a4mhd
title: "PR #19 A2: Add build-and-verify to github-release needs and fail closed on missing artifact-id/assets"
kind: bug
status: closed
priority: 2
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01ma283wpwyj9pa55v5n3zbswc
hold: null
hold_until: null
review: null
created_at: 2026-12-17T14:57:19.346Z
updated_at: 2026-12-17T15:00:28.251Z
started_at: 2026-12-17T14:57:20.679Z
closed_at: 2026-12-17T15:00:28.251Z
close_reason: "Fixed PR #19 Review A (A1, A2 at 77e33c5, CI 11/11 run 50082291409, publish rehearsal 50082275027) and merged PR #19 into master."
resolution: null
duplicate_of: null
---
PR #19 Review A A2 (.github/workflows/publish.yml:168): github-release needs only publish-pypi so needs.build-and-verify.outputs.artifact-id is empty.
