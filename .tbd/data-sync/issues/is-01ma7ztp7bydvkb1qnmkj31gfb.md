---
type: is
id: is-01ma7ztp7bydvkb1qnmkj31gfb
title: "metaproc PR #138 C6: release() gives up on first error silently; pool records host_slot_released anyway"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
hold: null
hold_until: null
created_at: 2026-12-19T20:27:54.986Z
updated_at: 2026-12-19T21:33:13.196Z
started_at: 2026-12-19T21:09:06.010Z
closed_at: 2026-12-19T21:33:13.196Z
close_reason: "Review C on jlevy/metaproc#138 addressed: C1 and C2 fixed on #137 (694f02e, 5a73872) and merged in 01e03014/feb4c415; C3-C11 fixed in b6aad2fd. Dispositions: https://github.com/jlevy/metaproc/pull/138#issuecomment-7875034578. CI run 50541593513 4/4 green."
resolution: null
duplicate_of: null
---
Low. jlevy/metaproc PR #138 review C (https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6426023484). host_admission.py:1414-1616; pool.py:1699-1713; scalar_admission.py:127-131.
