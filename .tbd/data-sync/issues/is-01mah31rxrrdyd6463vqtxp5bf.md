---
type: is
id: is-01mah31rxrrdyd6463vqtxp5bf
title: "Create fresh standalone single-commit PR (feat/mkdir-lock-v1) on master from verified Stack #23 top and cross-link #17/#21/#22"
kind: task
status: open
priority: 1
version: 2
labels: []
dependencies:
  - type: blocks
    target: is-01mah5wpx0qjm0wwdhhr7n5f06
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
created_at: 2026-12-23T09:17:22.743Z
updated_at: 2026-12-23T10:07:03.056Z
---
After Stack #23 (#17 -> #21 -> #22) is verified 11/11 green with all Review Q dispositions posted, create branch feat/mkdir-lock-v1 directly on origin/master with a single hand-crafted commit whose tree is byte-identical to refactor/mkdir-lock-v1-impl (verified with empty git diff --stat). Open one standalone PR referencing #17, #21, #22 (Stack #23) so the full development/review history remains recorded, add Metabrowser guided-review, verify 11/11 CI green, and present ready for user to close #17/#21/#22 and merge.
