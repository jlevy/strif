---
type: is
id: is-01m9y0k6c6wddb7rdg3374zxnc
title: "Rebase PR #17 (mkdir_lock) onto v3.2.0, add docs/file-locking.md, and refine flock-free/Git rationale"
kind: task
status: closed
priority: 1
version: 4
delegate: antigravity-29541715@spud10.local
labels: []
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
hold: null
hold_until: null
review: null
created_at: 2026-12-15T23:28:53.637Z
updated_at: 2026-12-15T23:30:56.495Z
started_at: 2026-12-15T23:29:01.714Z
closed_at: 2026-12-15T23:30:56.495Z
close_reason: "Rebased PR #17 onto v3.2.0 (f9920c7) at aa2f9d9, resolved C9 (50 public exports + runnable README blocks), added docs/file-locking.md, refined flock-free/Git rationale, and confirmed 11/11 CI checks pass."
resolution: null
duplicate_of: null
---
Rebase feat/file-locking (PR #17) cleanly onto v3.2.0 (origin/master, f9920c7), resolve C9 (EXPECTED_PUBLIC_EXPORTS = 50 exports and isolated README Python block execution), author comprehensive primary-source docs/file-locking.md, refine README.md and mkdir_lock.py docstring with flock-free wedged-state and Git lockfile comparison, and verify all 11 CI checks pass.
