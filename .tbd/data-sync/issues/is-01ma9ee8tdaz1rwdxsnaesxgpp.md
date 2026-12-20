---
type: is
id: is-01ma9ee8tdaz1rwdxsnaesxgpp
title: "metaproc PR #137 F3 (Low): no CHANGELOG entry for the hardened liveness layer"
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
created_at: 2026-12-20T10:02:31.117Z
updated_at: 2026-12-20T11:01:58.351Z
started_at: 2026-12-20T10:03:31.995Z
closed_at: 2026-12-20T11:01:58.351Z
close_reason: "Fixed on metaproc #137, now at af07a7d1: F1 in 1532ce75; F2 and A2 (zombie leader) in 96c243a4; F3 and F4 in db5b4659; the CI flake in af07a7d1. Each fix has a regression test that failed before it. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7885418917 (A2 also at https://github.com/jlevy/metaproc/pull/141#issuecomment-7885419247). CI 4/4 green at af07a7d1 (run 50614212073)."
resolution: null
duplicate_of: null
---
Review F (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6429506025). CHANGELOG.md [Unreleased]: kill remote_orchestrator/unverified_owner/--force, host-slots unknown/unreadable and null owner_alive, no reclaim without proof, orchestrator stops on lost lease, shared host name + machine id assumption.
