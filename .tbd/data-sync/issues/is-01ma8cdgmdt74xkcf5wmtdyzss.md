---
type: is
id: is-01ma8cdgmdt74xkcf5wmtdyzss
title: "tbd PR #387 C3 (High): strif reclaims on earlier boot and scopes on timens; guideline liveness rule and field lists disagree"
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
created_at: 2026-12-20T00:07:54.765Z
updated_at: 2026-12-20T00:41:04.234Z
started_at: 2026-12-20T00:12:06.699Z
closed_at: 2026-12-20T00:41:04.234Z
close_reason: Fixed on jlevy/tbd#387 in f38c1d9a and a370ed33 (head a370ed333c16b81c2733d49a4aada5e73a4c2972, CI run 50559292725 green); disposition reply https://github.com/jlevy/tbd/pull/387#issuecomment-7877644129. C2's pre-merge check at strif v4.0.0 is tracked in strif-ly2c.
resolution: null
duplicate_of: null
---
Severity High. Guideline :75-77, :170-173, :243-252, :334; python-modern-guidelines.md:77-78; brief :203-204, :308-310, :592-593, :628. Fix: adopt strif's final rule (rule 6.2: equal non-null machine_id, Linux initial PID namespace, exact differing boot ids, no generic host names); add timens and machine_id to field lists; replace same host/boot/PID-namespace statements. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
