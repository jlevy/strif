---
type: is
id: is-01ma9scvxhgv417vp8sdvh2zgq
title: "metaproc PR #137 G1: metaproc kill signals process groups of unverified PIDs from runpool-status.yaml"
kind: bug
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9qsqg3ft9m8q79gd2vjfs8
hold: null
hold_until: null
created_at: 2026-12-20T13:13:59.472Z
updated_at: 2026-12-20T13:58:45.711Z
started_at: 2026-12-20T13:14:25.025Z
closed_at: 2026-12-20T13:58:45.711Z
close_reason: "Fixed on metaproc #137 (3ad9161a, de749549; head c83304cb); dispositions https://github.com/jlevy/metaproc/pull/137#issuecomment-7887960785 and #issuecomment-7887960963"
resolution: null
duplicate_of: null
---
Medium, pre-existing. src/metaproc/commands/kill.py:300-305, src/metaproc/runpool/kill.py:81-200, runpool/status.py:56-73,131-157. kill_pool signals PIDs from the status with no identity check; after a crash/reboot it hits unrelated process groups. Review G: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6430219505
