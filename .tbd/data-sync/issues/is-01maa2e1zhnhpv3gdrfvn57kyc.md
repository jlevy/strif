---
type: is
id: is-01maa2e1zhnhpv3gdrfvn57kyc
title: "PR #137 I2: lease cleared by path after a check a racing owner wins"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01ma9z1dteqv7rp2hp4e6zsg8g
created_at: 2026-12-20T15:51:55.633Z
updated_at: 2026-12-20T15:57:08.074Z
closed_at: 2026-12-20T15:57:08.074Z
close_reason: "Fixed in jlevy/metaproc 61d1fb6f (PR #137, review I: I1-I7, I7 implemented). Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7889743702. CI run 50643808676: 4/4 green."
resolution: null
duplicate_of: null
---
Medium. src/metaproc/commands/kill.py:270-274, io/orchestrator_lease.py:243-265. Review https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6430796580
