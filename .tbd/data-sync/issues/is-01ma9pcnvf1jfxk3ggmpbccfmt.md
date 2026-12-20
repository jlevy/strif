---
type: is
id: is-01ma9pcnvf1jfxk3ggmpbccfmt
title: "tbd PR #387 D4 (Medium): guideline grew 39% (3,566 to 4,947 words), mostly by restating strif rule 6 and repeating the recovery scope"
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
created_at: 2026-12-20T12:21:27.535Z
updated_at: 2026-12-20T12:37:00.241Z
started_at: 2026-12-20T12:21:35.709Z
closed_at: 2026-12-20T12:37:00.241Z
close_reason: "Fixed in jlevy/tbd PR #387 at d859fcc7 (guideline, Python guideline) and 46e8a9f1 (brief, re-pinned to strif 5cf6ea9); head 46e8a9f188f16f954b19fb4c4017f24cc5f994b1. Confirmed by a 25-assertion text check (0 of 25 at ea77a7c0, 25 of 25 at head) and review D's runs repeated against strif 5cf6ea9."
resolution: null
duplicate_of: null
---
Review D on jlevy/tbd PR #387: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6430118607. Severity Medium. Files: guideline :79-85, :285-325, :431; python-modern-guidelines.md :77-80. Fix: replace :285-310 with the reviewer's 157-word scope bullet, :311-325 with the 138-word instance-ID bullet, shorten the crash-recovery bullet, and point the Python row to Prove Death Before Reclaiming; state the recovery scope once and link rule 6. Target: shorter than a370ed33 (4,425 words) plus only the new instance-ID and timeout points.
