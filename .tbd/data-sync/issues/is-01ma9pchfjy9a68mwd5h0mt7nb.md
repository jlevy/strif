---
type: is
id: is-01ma9pchfjy9a68mwd5h0mt7nb
title: "tbd PR #387 D2 (Medium): daily-pipeline sentence calls pipeline-<date> broken without the overlap condition that decides it"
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
created_at: 2026-12-20T12:21:23.058Z
updated_at: 2026-12-20T12:37:00.234Z
started_at: 2026-12-20T12:21:33.638Z
closed_at: 2026-12-20T12:37:00.234Z
close_reason: "Fixed in jlevy/tbd PR #387 at d859fcc7 (guideline, Python guideline) and 46e8a9f1 (brief, re-pinned to strif 5cf6ea9); head 46e8a9f188f16f954b19fb4c4017f24cc5f994b1. Confirmed by a 25-assertion text check (0 of 25 at ea77a7c0, 25 of 25 at head) and review D's runs repeated against strif 5cf6ea9."
resolution: null
duplicate_of: null
---
Review D on jlevy/tbd PR #387: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6430118607. Severity Medium. Files: guideline :315-319 and the PR description's Instance IDs item; compare brief :422-424 and strif reference :488-494. Fix: unsafe if a retry, second scheduler, or manual rerun can overlap; safe only when something outside the lock forbids overlap; a second live run in another boot or PID namespace takes the lock; correct the PR description's 'links rather than restates' claim. Evidence r2.
