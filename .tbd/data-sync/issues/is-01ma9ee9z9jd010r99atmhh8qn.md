---
type: is
id: is-01ma9ee9z9jd010r99atmhh8qn
title: "metaproc PR #137 F4 (Low): two limit statements broader than the code"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
hold: null
hold_until: null
created_at: 2026-12-20T10:02:32.297Z
updated_at: 2026-12-20T11:01:58.355Z
started_at: 2026-12-20T10:03:33.129Z
closed_at: 2026-12-20T11:01:58.355Z
close_reason: "Fixed on metaproc #137, now at af07a7d1: F1 in 1532ce75; F2 and A2 (zombie leader) in 96c243a4; F3 and F4 in db5b4659; the CI flake in af07a7d1. Each fix has a regression test that failed before it. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7885418917 (A2 also at https://github.com/jlevy/metaproc/pull/141#issuecomment-7885419247). CI 4/4 green at af07a7d1 (run 50614212073)."
resolution: null
duplicate_of: null
---
Review F (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6429506025). arch-authentication.md:1453-1458 (generic host / no machine id blocks only after a reboot); arch-runpool.md:487-488 (lease claim holds only for an earlier-boot lease; add strif's snapshot-clone sentence).
