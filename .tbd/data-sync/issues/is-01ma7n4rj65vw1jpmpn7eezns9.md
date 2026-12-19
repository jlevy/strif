---
type: is
id: is-01ma7n4rj65vw1jpmpn7eezns9
title: "tbd#387: refresh the PR body and run a follow-up review round before merge (three unreviewed commits reverse the reviewed kernel-lock advice)"
kind: task
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khq0tdbjxzvc5r39pn4vm
hold: null
hold_until: null
created_at: 2026-12-19T17:21:10.726Z
updated_at: 2026-12-19T20:58:13.096Z
started_at: 2026-12-19T20:18:46.687Z
closed_at: 2026-12-19T20:58:13.096Z
close_reason: "PR #387 body refreshed at head 0f30ad44 (guided-review head, testing note with Actions run 50537338099, summary without Tier 0-2, item 6 now a strif v4.0.0 merge gate, tbd-rm6u done by this PR); follow-up Review B posted and dispositioned (https://github.com/jlevy/tbd/pull/387#issuecomment-7874581079). Human check-offs in guided-review item 5 remain open, plus a new one to confirm B1's path-control rule."
resolution: null
duplicate_of: null
---
Target: jlevy/tbd PR #387 process state. Verified 2026-12-19: head 91add08e236b52ce4e10d110df30b9e74ac5c0c5, mergeable `clean`, 10/10 check-runs plus `DeepSource: Secrets` status = 11/11 green, 5 ahead / 0 behind `main` (87b5521), not in a stack.

Review state: one review only. Review A (senior, round 1) at 021ad05, verdict "request changes" (1 High, 4 Medium, 2 Low, 3 suggestions); dispositions for all 10 items at a8eaaca2. Three later commits are unreviewed: 2af9079c, 636f2d3a, 91add08e (232 insertions, 121 deletions; guideline grew 2,747 -> 3,688 words). 2af9079c reverses the reviewed recommendation: at a8eaaca2 the section "Use Kernel Locks Only on Verified Single-Host Local Paths" said a kernel lock "is the simplest crash-safe primitive" when every contender shares one host; at head the section is "Avoid OS Kernel Locks" and says "Do not recommend or default to OS advisory locks ... even for “local” tools". Under `pr-review-requirements: standard` this meets the additional-round signals (fix commits changed design; large relative to the reviewed diff), so ask the user before merge.

Do:
1. After the strif update lands on the branch, refresh the PR body: `guided-review` `comparison.head`, Testing note (new CI run), item 6 (strif reference is no longer "future work"), and the summary paragraph ("Tier 0-2" appears in the body but in neither document).
2. Run one follow-up review (kind=follow-up, letter B) covering a8eaaca2..new head, then address it.
3. Two human check-offs in guided-review item 5 remain open (name/placement; spot-check kernel/NFS/Windows claims).
