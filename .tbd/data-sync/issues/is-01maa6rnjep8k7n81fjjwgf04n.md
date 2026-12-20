---
type: is
id: is-01maa6rnjep8k7n81fjjwgf04n
title: "metaproc PR #137 J1: open_run_dir reads a link's owner and target in two lookups (race)"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01maa5y668p4gf83j6kt00j6kp
hold: null
hold_until: null
created_at: 2026-12-20T17:07:37.678Z
updated_at: 2026-12-20T17:40:26.009Z
started_at: 2026-12-20T17:07:57.839Z
closed_at: 2026-12-20T17:40:26.009Z
close_reason: Fixed in jlevy/metaproc#137 a37f5399 and 67860e24 (head 67860e24); dispositions https://github.com/jlevy/metaproc/pull/137#issuecomment-7891368398; CI run 50655889600 4/4 green
resolution: null
duplicate_of: null
---
Low, review J on metaproc PR #137 (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6431366670). Refs: src/metaproc/runpool/kill.py:106-155.
