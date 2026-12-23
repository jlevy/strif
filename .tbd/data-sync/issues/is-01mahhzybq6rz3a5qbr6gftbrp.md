---
type: is
id: is-01mahhzybq6rz3a5qbr6gftbrp
title: "PR #24 comment 7993775218 C5: Q13 EMFILE during acquire staging raises OSError instead of LockTimeoutError"
kind: task
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01mahgy310yzmzwy5vksqqa290
created_at: 2026-12-23T13:38:31.414Z
updated_at: 2026-12-23T13:38:31.414Z
---
Review URL: https://github.com/jlevy/strif/pull/24#issuecomment-7993775218 (C5). Severity: Low/observation. Under EMFILE, inspection returns io_error (never reclaims), while acquire staging raises OSError(EMFILE) immediately instead of LockTimeoutError(holder_state='unknown').
