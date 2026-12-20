---
type: is
id: is-01maa2e96wj5s0qbkgrj2e46hc
title: "PR #141 D1: recovery block re-reads the token at release time"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01ma9xe9sq87xj7bvsddpbygs9
created_at: 2026-12-20T15:52:03.036Z
updated_at: 2026-12-20T15:57:09.842Z
closed_at: 2026-12-20T15:57:09.842Z
close_reason: "Fixed in jlevy/metaproc 3e09bcd4 (D1, D2, D5, strif pin 3f0d189) and f5d24faa (D4); D3 by correcting the PR body (option 2). Dispositions: https://github.com/jlevy/metaproc/pull/141#issuecomment-7889805084. CI run 50646336985: lint and both test jobs green; distribution fails only on strif 4.0.0rc1 being unavailable on PyPI, as expected."
resolution: null
duplicate_of: null
---
Medium. arch-file-io-utilities.md:245-261, metaproc-operator-reference.md:584-599. Review https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6430667776
