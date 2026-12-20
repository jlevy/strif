---
type: is
id: is-01ma9scx1b195hh6qpqm6tp8kg
title: "metaproc PR #137 G2: metaproc kill follows symlinked run-dir entries and trusts records any writer of .state/ can forge"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9qsqg3ft9m8q79gd2vjfs8
hold: null
hold_until: null
created_at: 2026-12-20T13:14:00.619Z
updated_at: 2026-12-20T13:58:45.719Z
started_at: 2026-12-20T13:14:26.028Z
closed_at: 2026-12-20T13:58:45.719Z
close_reason: "Fixed on metaproc #137 (3ad9161a, de749549; head c83304cb); dispositions https://github.com/jlevy/metaproc/pull/137#issuecomment-7887960785 and #issuecomment-7887960963"
resolution: null
duplicate_of: null
---
Low, pre-existing. commands/kill.py, runpool/kill.py: no O_NOFOLLOW on .state/lease/status, no check of record writer vs target. Review G: https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6430219505
