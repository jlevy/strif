---
type: is
id: is-01ma8cdhyp40trnazf48ky90c5
title: "tbd PR #387 C5 (Medium): fallback lock without automatic reclaim is undefined and the guideline's checklist rejects it"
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
created_at: 2026-12-20T00:07:56.118Z
updated_at: 2026-12-20T00:41:04.237Z
started_at: 2026-12-20T00:12:07.907Z
closed_at: 2026-12-20T00:41:04.237Z
close_reason: Fixed on jlevy/tbd#387 in f38c1d9a and a370ed33 (head a370ed333c16b81c2733d49a4aada5e73a4c2972, CI run 50559292725 green); disposition reply https://github.com/jlevy/tbd/pull/387#issuecomment-7877644129. C2's pre-merge check at strif v4.0.0 is tracked in strif-ly2c.
resolution: null
duplicate_of: null
---
Severity Medium. Guideline :52-54, :66, :160-165, :177-181, :266-269, :346-348; brief :620-631. Fix (pick one): state the minimum for a no-reclaim lock and scope properties 4-5 to locks that reclaim automatically or release on another's behalf; or remove the option. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
