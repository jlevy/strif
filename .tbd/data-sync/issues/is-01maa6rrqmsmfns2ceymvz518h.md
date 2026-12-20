---
type: is
id: is-01maa6rrqmsmfns2ceymvz518h
title: "metaproc PR #137 J4: lease-lock timeout after signaling ends kill with no result, names /proc/self/fd"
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
created_at: 2026-12-20T17:07:40.916Z
updated_at: 2026-12-20T17:40:26.022Z
started_at: 2026-12-20T17:08:00.697Z
closed_at: 2026-12-20T17:40:26.022Z
close_reason: Fixed in jlevy/metaproc#137 a37f5399 and 67860e24 (head 67860e24); dispositions https://github.com/jlevy/metaproc/pull/137#issuecomment-7891368398; CI run 50655889600 4/4 green
resolution: null
duplicate_of: null
---
Low, review J on metaproc PR #137 (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6431366670). Refs: src/metaproc/commands/kill.py:290-327.
