---
type: is
id: is-01maa2ebwc5hb8rxrc6k09z410
title: "PR #141 D4: uv source gate accepts any registry; allowance exempts every source"
kind: bug
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma9xe9sq87xj7bvsddpbygs9
created_at: 2026-12-20T15:52:05.771Z
updated_at: 2026-12-20T15:57:09.853Z
closed_at: 2026-12-20T15:57:09.853Z
close_reason: "Fixed in jlevy/metaproc 3e09bcd4 (D1, D2, D5, strif pin 3f0d189) and f5d24faa (D4); D3 by correcting the PR body (option 2). Dispositions: https://github.com/jlevy/metaproc/pull/141#issuecomment-7889805084. CI run 50646336985: lint and both test jobs green; distribution fails only on strif 4.0.0rc1 being unavailable on PyPI, as expected."
resolution: null
duplicate_of: null
---
Low. devtools/check_supply_chain.py:128,154,156; [build-system] not read. Review https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6430667776
