---
type: is
id: is-01ma9pcgaa1hp5n7z5g8ev39pc
title: "tbd PR #387 D1 (High): instance-ID example (StatefulSet pod name) omits one ID per container; two containers of one pod can hold a shared lock at once"
kind: bug
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9p7k8c949xphb35yvxr9fa
hold: null
hold_until: null
created_at: 2026-12-20T12:21:21.866Z
updated_at: 2026-12-20T12:37:00.228Z
started_at: 2026-12-20T12:21:32.329Z
closed_at: 2026-12-20T12:37:00.228Z
close_reason: "Fixed in jlevy/tbd PR #387 at d859fcc7 (guideline, Python guideline) and 46e8a9f1 (brief, re-pinned to strif 5cf6ea9); head 46e8a9f188f16f954b19fb4c4017f24cc5f994b1. Confirmed by a 25-assertion text check (0 of 25 at ea77a7c0, 25 of 25 at head) and review D's runs repeated against strif 5cf6ea9."
resolution: null
duplicate_of: null
---
Review D (follow-up, round 4) on jlevy/tbd PR #387: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6430118607. Severity High. Files: packages/tbd/docs/guidelines/file-locking-and-concurrency-guidelines.md :311-325 (example at :312) and quick scan :457-458; compare brief :417-419 and strif reference :477-481. Fix: name <pod>/<container> beside the pod-name example for containers that do not share a PID namespace; quick-scan item covers a pod's containers. Evidence r1.
