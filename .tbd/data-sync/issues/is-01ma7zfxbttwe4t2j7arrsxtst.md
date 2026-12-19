---
type: is
id: is-01ma7zfxbttwe4t2j7arrsxtst
title: "strif#17: consider a public clock-independent process-identity/liveness helper (start_ticks / raw start time) so metaproc can fix D1 with shared code"
kind: task
status: open
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T20:22:01.850Z
updated_at: 2026-12-19T20:44:07.822Z
---

## Notes

Coordinator decision (tentative): not in v4.0.0; keep public API surface minimal. metaproc implements start_ticks identity in its own process_liveness for D1. Revisit after rc1 if a second consumer needs it.
