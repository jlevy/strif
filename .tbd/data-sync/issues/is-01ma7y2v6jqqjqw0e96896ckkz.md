---
type: is
id: is-01ma7y2v6jqqjqw0e96896ckkz
title: "dir_lock: support cross-user locks (mode= parameter or inherited parent permission bits)"
kind: feature
status: open
priority: 3
version: 1
labels:
  - mkdir-lock-followup
dependencies: []
created_at: 2026-12-19T19:57:25.074Z
updated_at: 2026-12-19T19:57:25.074Z
---
Follow-up to PR #17 Review K finding K1 (option 2). Round 7 declared the same-user precondition and made cross-user failures clear (PermissionError naming the precondition, denied commit rename treated as contention when lock_path holds a lock, WARNING on denied reclaim). Supporting several users would create .<name>.locktmp/, stage, and lock directories with the parent's group and other bits (or a filelock-style mode= parameter). Weigh against Review J findings J1/J2 (a co-tenant with write access to .locktmp/) and J4 (records must then stay readable by other participants). Files: src/strif/dir_lock.py, docs/mkdir-lock-reference.md (Operational Boundaries, comparison matrix row), README Semantics and Limits.
