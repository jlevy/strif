---
type: is
id: is-01ma833b63bvdcmy6cnqdpkpyd
title: "metaproc: runpool/backend.py compares wall-clock psutil create_time with == for descendant identity (clock step makes live descendants look recycled)"
kind: bug
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
created_at: 2026-12-19T21:25:04.323Z
updated_at: 2026-12-19T21:25:04.323Z
---
Deferred from PR jlevy/metaproc#137 review D (D1 note). src/metaproc/runpool/backend.py _same_process and _same_running_process compare psutil.Process(pid).create_time() with == against a recorded value. On Linux psutil derives create_time from start ticks plus the current btime, so a wall-clock step changes it and a live descendant reads as dead or recycled (its group may then not be killed or pruned correctly). Outside the #137/#138 diff. Fix: record start_ticks (metaproc.io.process_liveness.process_start_ticks) with the identity and compare it with process_identity_matches, as #137 now does for leases, slots and locks.
