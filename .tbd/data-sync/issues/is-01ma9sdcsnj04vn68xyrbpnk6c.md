---
type: is
id: is-01ma9sdcsnj04vn68xyrbpnk6c
title: "metaproc PR #141 B4: agent processes inherit STRIF_LOCK_INSTANCE_ID into another PID namespace"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01ma9qsqg3ft9m8q79gd2vjfs8
created_at: 2026-12-20T13:14:16.757Z
updated_at: 2026-12-20T13:58:51.184Z
closed_at: 2026-12-20T13:58:51.184Z
close_reason: "Fixed on metaproc #141 (3e071aee, 87688f8d, 982df946; head 982df946); disposition https://github.com/jlevy/metaproc/pull/141#issuecomment-7887993239"
resolution: null
duplicate_of: null
---
Low in review, raised to Medium by the coordinator (Review C reproduced it). adapters/base.py:64-76 agent_seed_env(), dispatch/slot_coordinator.py:889. Review B: https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6430220933 ; Review C reproduction: https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6430232949
