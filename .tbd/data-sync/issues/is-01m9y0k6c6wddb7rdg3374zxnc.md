---
type: is
id: is-01m9y0k6c6wddb7rdg3374zxnc
title: "Rebase PR #17 (mkdir_lock) onto v3.2.0, add docs/file-locking.md, and refine flock-free/Git rationale"
kind: task
status: in_progress
priority: 1
version: 3
delegate: antigravity-29541715@spud10.local
labels: []
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
hold: null
hold_until: null
created_at: 2026-12-15T23:28:53.637Z
updated_at: 2026-12-15T23:29:01.715Z
started_at: 2026-12-15T23:29:01.714Z
---
Rebase feat/file-locking (PR #17) cleanly onto v3.2.0 (origin/master, f9920c7), resolve C9 (EXPECTED_PUBLIC_EXPORTS = 50 exports and isolated README Python block execution), author comprehensive primary-source docs/file-locking.md, refine README.md and mkdir_lock.py docstring with flock-free wedged-state and Git lockfile comparison, and verify all 11 CI checks pass.
