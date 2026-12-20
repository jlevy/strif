---
type: is
id: is-01ma9r0e9hw87azm9hbwdwsbxh
title: "tbd PR #387: re-pin to strif 9ba82a6 and keep instance IDs from sandboxed children (inherited STRIF_LOCK_INSTANCE_ID)"
kind: task
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9p7k8c949xphb35yvxr9fa
hold: null
hold_until: null
created_at: 2026-12-20T12:49:43.729Z
updated_at: 2026-12-20T13:01:21.782Z
started_at: 2026-12-20T12:49:49.852Z
closed_at: 2026-12-20T13:01:21.782Z
close_reason: "Fixed in jlevy/tbd PR #387 at 81f3120a (head 81f3120aab516e8f1a00ab09be5f5ccf9bad62f0): brief and PR body table re-pinned to strif 9ba82a6; one clause in the guideline's instance-ID point keeps the ID from sandboxed or namespaced children. Run at 9ba82a6: a child in a new PID namespace that kept the inherited variable took the parent's live lock (4 ms); unset, it timed out with unknown. CI run 50627297514 green."
resolution: null
duplicate_of: null
---
Coordinator follow-up during review D on jlevy/tbd PR #387: strif PR #17 moved to 9ba82a61d4b80eba6056f4f3fce44f929682c451 (docs only: children inherit STRIF_LOCK_INSTANCE_ID; a child in another PID namespace that keeps it takes its parent's live lock). Re-pin the research brief and PR body table from 5cf6ea9 to 9ba82a6; add at most one clause to the guideline's instance-ID point: pass-through code must not hand the ID to sandboxed or namespaced children.
