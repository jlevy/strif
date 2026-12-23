---
type: is
id: is-01mahhzxw1y94cddgtp8qe5j9n
title: "PR #24 comment 7993775218 C4: 4x4 thread SIGKILL recovery 16-21ms vs 10ms target"
kind: task
status: closed
priority: 3
version: 2
labels: []
dependencies: []
parent_id: is-01mahgy310yzmzwy5vksqqa290
review: null
created_at: 2026-12-23T13:38:30.910Z
updated_at: 2026-12-23T13:45:29.237Z
closed_at: 2026-12-23T13:45:29.237Z
close_reason: "Declined: 0 overlap violations across 12,698 holds and 680 kills; 16-thread scheduling jitter with fsync=True on 4 vCPUs and 300s auto-pruning of stage-* dirs are expected and not worth extra hot-path complexity."
resolution: null
duplicate_of: null
---
Review URL: https://github.com/jlevy/strif/pull/24#issuecomment-7993775218 (C4). Severity: Low/observation. 4 processes x 4 threads SIGKILL stress had 16.1-21.7 ms recovery vs 10 ms target in strif-8kcp and ~800 stage-* dirs pruned after 300 s; 0 violations.
