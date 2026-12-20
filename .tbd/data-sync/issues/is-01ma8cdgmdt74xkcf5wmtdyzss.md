---
type: is
id: is-01ma8cdgmdt74xkcf5wmtdyzss
title: "tbd PR #387 C3 (High): strif reclaims on earlier boot and scopes on timens; guideline liveness rule and field lists disagree"
kind: bug
status: in_progress
priority: 1
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma84svbvvvs2ng7hc5vsr3fr
hold: null
hold_until: null
created_at: 2026-12-20T00:07:54.765Z
updated_at: 2026-12-20T00:12:06.699Z
started_at: 2026-12-20T00:12:06.699Z
---
Severity High. Guideline :75-77, :170-173, :243-252, :334; python-modern-guidelines.md:77-78; brief :203-204, :308-310, :592-593, :628. Fix: adopt strif's final rule (rule 6.2: equal non-null machine_id, Linux initial PID namespace, exact differing boot ids, no generic host names); add timens and machine_id to field lists; replace same host/boot/PID-namespace statements. Review: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045 (review C, follow-up round 3, at 0f30ad44).
