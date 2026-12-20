---
type: is
id: is-01ma9xe9sq87xj7bvsddpbygs9
title: "metaproc #141 review D: fix D1-D5 (recovery block TOCTOU+cwd code exec, supply-chain gate)"
kind: task
status: closed
priority: 1
version: 8
delegate: claude-code@vm
labels: []
dependencies: []
child_order_hints:
  - is-01maa2e96wj5s0qbkgrj2e46hc
  - is-01maa2ea1rga65sktv9eav0v6m
  - is-01maa2eaxrrbvzg5jcbfamakaa
  - is-01maa2ebwc5hb8rxrc6k09z410
  - is-01maa2ecwsaafsvy2v3527n1nm
hold: null
hold_until: null
created_at: 2026-12-20T14:24:40.759Z
updated_at: 2026-12-20T15:57:09.864Z
started_at: 2026-12-20T15:51:09.347Z
closed_at: 2026-12-20T15:57:09.864Z
close_reason: "Fixed in jlevy/metaproc 3e09bcd4 (D1, D2, D5, strif pin 3f0d189) and f5d24faa (D4); D3 by correcting the PR body (option 2). Dispositions: https://github.com/jlevy/metaproc/pull/141#issuecomment-7889805084. CI run 50646336985: lint and both test jobs green; distribution fails only on strif 4.0.0rc1 being unavailable on PyPI, as expected."
resolution: null
duplicate_of: null
---
