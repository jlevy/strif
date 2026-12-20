---
type: is
id: is-01ma8dvewacq3q1cndxkrjey2z
title: "metaproc #138: CI test (3.14, pure) failed on negative simulated start ticks"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma83m0dv6mxq1dqex94rmny7
hold: null
hold_until: null
created_at: 2026-12-20T00:33:00.298Z
updated_at: 2026-12-20T00:33:12.027Z
started_at: 2026-12-20T00:33:03.292Z
closed_at: 2026-12-20T00:33:12.027Z
close_reason: Fixed on jlevy/metaproc#138 in 7bccfe01; CI run 50555935524 green
resolution: null
duplicate_of: null
---
test_live_slot_holder_seen_from_another_time_namespace_is_not_reclaimed recorded live start ticks minus 100000, negative on a runner up less than 1000 s; fixed by recording half the live value in three tests (7bccfe01).
