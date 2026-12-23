---
type: is
id: is-01mah31rxrrdyd6463vqtxp5bf
title: "Create fresh standalone single-commit PR (feat/mkdir-lock-v1) on master from verified Stack #23 top and cross-link #17/#21/#22"
kind: task
status: closed
priority: 1
version: 3
labels: []
dependencies:
  - type: blocks
    target: is-01mah5wpx0qjm0wwdhhr7n5f06
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
review: null
created_at: 2026-12-23T09:17:22.743Z
updated_at: 2026-12-23T11:25:00.142Z
closed_at: 2026-12-23T11:25:00.142Z
close_reason: "Opened standalone single-commit PR #24 (https://github.com/jlevy/strif/pull/24, branch feat/mkdir-lock-v1 @ 0328832, tree byte-identical to aa80d81) with autonomous network-FS verifier & publish.yml pre-release gate."
resolution: null
duplicate_of: null
---
After Stack #23 (#17 -> #21 -> #22) is verified 11/11 green with all Review Q dispositions posted, create branch feat/mkdir-lock-v1 directly on origin/master with a single hand-crafted commit whose tree is byte-identical to refactor/mkdir-lock-v1-impl (verified with empty git diff --stat). Open one standalone PR referencing #17, #21, #22 (Stack #23) so the full development/review history remains recorded, add Metabrowser guided-review, verify 11/11 CI green, and present ready for user to close #17/#21/#22 and merge.
