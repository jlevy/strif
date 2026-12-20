---
type: is
id: is-01maagpzsfjs1e2xknwt8vecnk
title: Drop STRIF_LOCK_INSTANCE_ID and instance_id from mkdir_lock/v1.0
kind: bug
status: in_progress
priority: 1
version: 5
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq15hw1mqtemb1br9qsd2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:01:28.366Z
updated_at: 2026-12-20T22:15:01.055Z
started_at: 2026-12-20T20:02:09.032Z
---
Layer 3: Remove ambient env var STRIF_LOCK_INSTANCE_ID (LOCK_INSTANCE_ID_ENV), instance_id= parameters on mkdir_lock/acquire_mkdir_lock/release_mkdir_lock/MkdirLock, owner.instance_id, and Kubernetes $(NAME)/${NAME} template regexes. Resolves Audit A child-inheritance lock-theft footgun (strif-8kyh), the impossible-to-opt-out API bug, and Astra P5 (K8s CronJob Forbid + podReplacementPolicy: Failed overstatement). Preserves v1.x additive path via unknown-key ignoring.

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 599afcc4, 11/11 CI green in run 50686734632, independently Approved with 0 findings remaining). Ready for Astra/human review; close on merge.
