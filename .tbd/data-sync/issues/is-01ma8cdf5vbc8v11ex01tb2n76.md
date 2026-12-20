---
type: is
id: is-01ma8cdf5vbc8v11ex01tb2n76
title: "tbd PR #387 C1 (High): path-control rule dropped the contender conditions; a kernel lock can meet every precondition and exclude nobody"
kind: bug
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma84svbvvvs2ng7hc5vsr3fr
hold: null
hold_until: null
created_at: 2026-12-20T00:07:53.275Z
updated_at: 2026-12-20T00:41:04.227Z
started_at: 2026-12-20T00:12:05.444Z
closed_at: 2026-12-20T00:41:04.227Z
close_reason: Fixed on jlevy/tbd#387 in f38c1d9a and a370ed33 (head a370ed333c16b81c2733d49a4aada5e73a4c2972, CI run 50559292725 green); disposition reply https://github.com/jlevy/tbd/pull/387#issuecomment-7877644129. C2's pre-merge check at strif v4.0.0 is tracked in strif-ly2c.
resolution: null
duplicate_of: null
---
Severity High. Guideline :18-27, :55-56, :67, :163-164, :227-228, :340-343; brief :185-187, :590-592, :631; code-review-rules.md:187. Fix: restore 'every process that can reach the protected state runs on this host and resolves the same lock file' beside path control; lock for user-chosen/shared state lives beside it and is portable; qualify XDG_RUNTIME_DIR and /run examples; carry into brief and code-review-rules. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
