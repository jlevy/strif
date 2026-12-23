---
type: is
id: is-01mahhzybq6rz3a5qbr6gftbrp
title: "PR #24 comment 7993775218 C5: Q13 EMFILE during acquire staging raises OSError instead of LockTimeoutError"
kind: task
status: closed
priority: 3
version: 2
labels: []
dependencies: []
parent_id: is-01mahgy310yzmzwy5vksqqa290
review: null
created_at: 2026-12-23T13:38:31.414Z
updated_at: 2026-12-23T13:45:29.554Z
closed_at: 2026-12-23T13:45:29.554Z
close_reason: "Rebutted: Q13 applies to inspection (_inspect_lock_path at src/strif/mkdir_locking.py:2607, verified by test_q13_inspection_io_error_reports_unknown_not_invalid); own staging FD exhaustion (_prepare_stage_dir at src/strif/mkdir_locking.py:2520) should fail fast with OSError(EMFILE)."
resolution: null
duplicate_of: null
---
Review URL: https://github.com/jlevy/strif/pull/24#issuecomment-7993775218 (C5). Severity: Low/observation. Under EMFILE, inspection returns io_error (never reclaims), while acquire staging raises OSError(EMFILE) immediately instead of LockTimeoutError(holder_state='unknown').
