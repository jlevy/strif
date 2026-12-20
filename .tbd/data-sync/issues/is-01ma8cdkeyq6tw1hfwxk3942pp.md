---
type: is
id: is-01ma8cdkeyq6tw1hfwxk3942pp
title: "tbd PR #387 C7 (Medium): linked strif reference Part 1 gives the opposite answer on when a kernel lock is right"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma84svbvvvs2ng7hc5vsr3fr
hold: null
hold_until: null
created_at: 2026-12-20T00:07:57.661Z
updated_at: 2026-12-20T00:41:04.240Z
started_at: 2026-12-20T00:12:09.273Z
closed_at: 2026-12-20T00:41:04.240Z
close_reason: Fixed on jlevy/tbd#387 in f38c1d9a and a370ed33 (head a370ed333c16b81c2733d49a4aada5e73a4c2972, CI run 50559292725 green); disposition reply https://github.com/jlevy/tbd/pull/387#issuecomment-7877644129. C2's pre-merge check at strif v4.0.0 is tracked in strif-ly2c.
resolution: null
duplicate_of: null
---
Severity Medium. Guideline :25-27, :31-34, :55-56, :334; brief :12-15; strif reference :172-174, :182-186. Fix (pick one): agreement as merge-gate condition at v4.0.0; or link Part 2 and say lock-kind choice follows this guideline. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
