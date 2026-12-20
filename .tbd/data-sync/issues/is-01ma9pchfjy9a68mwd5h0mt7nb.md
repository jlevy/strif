---
type: is
id: is-01ma9pchfjy9a68mwd5h0mt7nb
title: "tbd PR #387 D2 (Medium): daily-pipeline sentence calls pipeline-<date> broken without the overlap condition that decides it"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma9p7k8c949xphb35yvxr9fa
created_at: 2026-12-20T12:21:23.058Z
updated_at: 2026-12-20T12:21:23.058Z
---
Review D on jlevy/tbd PR #387: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6430118607. Severity Medium. Files: guideline :315-319 and the PR description's Instance IDs item; compare brief :422-424 and strif reference :488-494. Fix: unsafe if a retry, second scheduler, or manual rerun can overlap; safe only when something outside the lock forbids overlap; a second live run in another boot or PID namespace takes the lock; correct the PR description's 'links rather than restates' claim. Evidence r2.
