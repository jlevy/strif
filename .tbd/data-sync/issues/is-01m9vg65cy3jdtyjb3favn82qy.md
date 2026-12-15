---
type: is
id: is-01m9vg65cy3jdtyjb3favn82qy
title: "PR #15 A2: Make the lock test exercise a read under contention"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01m9vg63xv77fzp2yc642qndfk
review: null
created_at: 2026-12-15T00:03:40.572Z
updated_at: 2026-12-15T00:52:23.666Z
closed_at: 2026-12-15T00:52:23.666Z
close_reason: "fixed: in `1fd7b25` (PR #18): replaced racy loop in `test_atomic_var_concurrent_updates_and_locked_str` with deterministic `threading.Event` contention test verifying `lock.acquire(blocki"
resolution: null
duplicate_of: null
---
PR #15 A2 (High) at tests/test_atomic_var.py:115
Review: https://github.com/jlevy/strif/pull/15#pullrequestreview-6341680545
Thread: https://github.com/jlevy/strif/pull/15#discussion_r4921985832
