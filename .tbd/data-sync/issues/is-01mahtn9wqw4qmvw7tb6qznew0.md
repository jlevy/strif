---
type: is
id: is-01mahtn9wqw4qmvw7tb6qznew0
title: "Lock liveness: identity cached per process, so the snapshot-clone remedy misses running processes"
kind: bug
status: in_progress
priority: 1
version: 2
delegate: antigravity-72e84a5c@spud10.local
labels:
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T16:09:59.959Z
updated_at: 2026-12-23T16:16:24.744Z
started_at: 2026-12-23T16:16:24.743Z
---
Review finding X1 on PR 24 (reviewed at 5ee7042). Related to strif-s8au.
1. Hostname and machine ID are read once per process (_self_identity_cache, _local_machine_id lru_cache, platform.node). A process running before a VM snapshot, and any child it forks, keeps the old identity after the orchestrator assigns a new one, so the documented 'ensure unique machine IDs' remedy does not work for it. Shown live by the reviewer.
2. Windows has no boot check: cold-booted clones with the same MachineGuid and hostname are not fail-closed, contrary to README. By reading, not run.
3. Before v1.0 is frozen: readers must ignore unknown keys, so a later version cannot add a safety condition. Consider a reserved 'requires' array that makes older readers treat the holder as unknown.
Items 1 and 3 depend on the open owner decision in strif-s8au.
