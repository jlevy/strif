---
type: is
id: is-01maa2ea1rga65sktv9eav0v6m
title: "PR #141 D2: recovery block runs code planted in the working directory"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01ma9xe9sq87xj7bvsddpbygs9
created_at: 2026-12-20T15:52:03.896Z
updated_at: 2026-12-20T15:57:09.848Z
closed_at: 2026-12-20T15:57:09.848Z
close_reason: "Fixed in jlevy/metaproc 3e09bcd4 (D1, D2, D5, strif pin 3f0d189) and f5d24faa (D4); D3 by correcting the PR body (option 2). Dispositions: https://github.com/jlevy/metaproc/pull/141#issuecomment-7889805084. CI run 50646336985: lint and both test jobs green; distribution fails only on strif 4.0.0rc1 being unavailable on PyPI, as expected."
resolution: null
duplicate_of: null
---
Medium. Same blocks: python3 -c / uv run without --no-config / python -c. Review https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6430667776
