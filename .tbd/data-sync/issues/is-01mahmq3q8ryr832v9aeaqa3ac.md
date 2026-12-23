---
type: is
id: is-01mahmq3q8ryr832v9aeaqa3ac
title: "9p: acquire_mkdir_lock raises spurious FileNotFoundError under cross-host contention with SIGKILLs"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: antigravity-72e84a5c@spud10.local
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T14:26:07.720Z
updated_at: 2026-12-23T15:12:36.103Z
started_at: 2026-12-23T15:12:36.102Z
---
Seen once at bc282ac in 45 s of contention from two VMs (2 processes each, SIGKILL about every 4 s) on a virtio-9p share: FileNotFoundError on rename(.nine.lock.locktmp/stage-<token>, nine.lock). 142 holds completed with 0 exclusion violations. _try_commit_stage re-raises ENOENT when stage_dir.exists() is still true, so this is likely a transient ENOENT on the destination or a stale dentry. It fails loudly and safely. Not seen on NFSv4.2 or NFSv3.
