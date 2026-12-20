---
type: is
id: is-01maagpzsfjs1e2xknwt8vecnk
title: Drop STRIF_LOCK_INSTANCE_ID and instance_id from mkdir_lock/v1.0
kind: bug
status: in_progress
priority: 1
version: 3
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq15hw1mqtemb1br9qsd2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:01:28.366Z
updated_at: 2026-12-20T20:02:09.032Z
started_at: 2026-12-20T20:02:09.032Z
---
Remove ambient env var STRIF_LOCK_INSTANCE_ID (LOCK_INSTANCE_ID_ENV), the instance_id= parameter on mkdir_lock/acquire_mkdir_lock/release_mkdir_lock/MkdirLock, mandatory owner.instance_id in lock_info.json and guard-* records, and fragile Kubernetes $(NAME)/${NAME} template regexes. Eliminates the child-inheritance live-lock-theft footgun (seen in metaproc#141 B4/C and strif-8kyh) and the impossible-to-opt-out API bug (src/strif/mkdir_locking.py:1237-1262). Because mkdir_lock/v1.x is additive, explicit-only instance_id can be added in v1.1 if ever genuinely required.
