---
type: is
id: is-01ma9pcjsjq6vyey3ygkgj8bf2
title: "tbd PR #387 D3 (Medium): holder_state actions: 'dead' invites turning reclaim on (takes a live lock); 'running' may be this process (not reentrant)"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9p7k8c949xphb35yvxr9fa
hold: null
hold_until: null
created_at: 2026-12-20T12:21:24.402Z
updated_at: 2026-12-20T12:37:00.237Z
started_at: 2026-12-20T12:21:34.696Z
closed_at: 2026-12-20T12:37:00.237Z
close_reason: "Fixed in jlevy/tbd PR #387 at d859fcc7 (guideline, Python guideline) and 46e8a9f1 (brief, re-pinned to strif 5cf6ea9); head 46e8a9f188f16f954b19fb4c4017f24cc5f994b1. Confirmed by a 25-assertion text check (0 of 25 at ea77a7c0, 25 of 25 at head) and review D's runs repeated against strif 5cf6ea9."
resolution: null
duplicate_of: null
---
Review D on jlevy/tbd PR #387: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6430118607. Severity Medium. Files: guideline :361-366; compare brief :443-447, strif reference :526-535, dir_lock.py :1045-1048, :2826-2830. strif fixed its wording at 5cf6ea9 (PR #17 head): never switch reclaim_dead on; retry reclaims only if caller already passed reclaim_dead=True and the timeout came first; else escalate. Re-pin brief and PR body table to 5cf6ea9. Evidence r3, r4.
