---
type: is
id: is-01ma86rka18gnpk3b6n5d54sb7
title: "metaproc PR #138 D1: start ticks compared across time namespaces; contender reclaims a live slot (stack-level, owned by #137; same as #137 E3)"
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
created_at: 2026-12-19T22:29:06.497Z
updated_at: 2026-12-19T23:55:39.917Z
started_at: 2026-12-19T23:05:53.392Z
closed_at: 2026-12-19T23:55:39.916Z
close_reason: Fixed on jlevy/metaproc#138 (head 7bccfe01); disposition https://github.com/jlevy/metaproc/pull/138#issuecomment-7877031070
resolution: null
duplicate_of: null
---
Medium, stack-level, owning layer #137. process_liveness.py:308-323, :419-425, :523-528; host_admission.py:1478-1508, :727-739, :944-962; orchestrator_lease.py:132-155, :254-258. Fixed in #137 (strif-5c17) and ported to slot/guard records here. Review: https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6426751769
