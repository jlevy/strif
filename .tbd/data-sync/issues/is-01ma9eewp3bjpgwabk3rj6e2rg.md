---
type: is
id: is-01ma9eewp3bjpgwabk3rj6e2rg
title: "metaproc PR #141 A6 (Low): the V-B timeout hint says wait even when waiting cannot help"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
created_at: 2026-12-20T10:02:51.459Z
updated_at: 2026-12-20T10:02:51.459Z
---
Review A (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6429533174). src/metaproc/dispatch/slot_coordinator.py:236-241. Append the fan-out hint only when exc.holder_token is not None, conditionally.
