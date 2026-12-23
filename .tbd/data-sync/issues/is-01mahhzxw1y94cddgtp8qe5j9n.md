---
type: is
id: is-01mahhzxw1y94cddgtp8qe5j9n
title: "PR #24 comment 7993775218 C4: 4x4 thread SIGKILL recovery 16-21ms vs 10ms target"
kind: task
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01mahgy310yzmzwy5vksqqa290
created_at: 2026-12-23T13:38:30.910Z
updated_at: 2026-12-23T13:38:30.910Z
---
Review URL: https://github.com/jlevy/strif/pull/24#issuecomment-7993775218 (C4). Severity: Low/observation. 4 processes x 4 threads SIGKILL stress had 16.1-21.7 ms recovery vs 10 ms target in strif-8kcp and ~800 stage-* dirs pruned after 300 s; 0 violations.
