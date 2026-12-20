---
type: is
id: is-01ma9pcgaa1hp5n7z5g8ev39pc
title: "tbd PR #387 D1 (High): instance-ID example (StatefulSet pod name) omits one ID per container; two containers of one pod can hold a shared lock at once"
kind: bug
status: open
priority: 1
version: 1
labels: []
dependencies: []
parent_id: is-01ma9p7k8c949xphb35yvxr9fa
created_at: 2026-12-20T12:21:21.866Z
updated_at: 2026-12-20T12:21:21.866Z
---
Review D (follow-up, round 4) on jlevy/tbd PR #387: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6430118607. Severity High. Files: packages/tbd/docs/guidelines/file-locking-and-concurrency-guidelines.md :311-325 (example at :312) and quick scan :457-458; compare brief :417-419 and strif reference :477-481. Fix: name <pod>/<container> beside the pod-name example for containers that do not share a PID namespace; quick-scan item covers a pod's containers. Evidence r1.
