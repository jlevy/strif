---
type: is
id: is-01m9tsvyg9s8bz8x24cncktmnd
title: Add red-first concurrency, ABA, symlink, Windows-mock, and multi-process counter-oracle tests for file_lock
kind: task
status: in_progress
priority: 1
version: 2
delegate: antigravity-ace24e89@macbookpro
labels: []
dependencies: []
parent_id: is-01m9tsvqkv0799kgfn357jrk6r
hold: null
hold_until: null
created_at: 2026-12-14T17:33:37.150Z
updated_at: 2026-12-15T00:07:24.821Z
started_at: 2026-12-15T00:07:24.819Z
---
Add tests/test_file_lock.py covering local_file_lock, dir_lock (reclaim_dead=False and True), deterministic two-waiter stale-reclaim ABA, displaced late-release safety, symlink/ELOOP/EACCES fail-closed refusal, lost NFS RENAME reply recovery, sidecar pruning, Windows PermissionError retry mocks, live stdlib scoped-liveness checks (boot_id/pidns/PID reuse/zombie/AccessDenied/missing scope), and multi-process read-yield-write counter-oracle stress test. Pass make lint (codespell, ruff, basedpyright), make test, make build, and GitHub Actions Python 3.10-3.14 CI. Reference: https://github.com/jlevy/tbd/blob/main/docs/project/research/current/research-2026-12-13-file-locking-and-concurrency.md and https://github.com/jlevy/tbd/pull/387.
