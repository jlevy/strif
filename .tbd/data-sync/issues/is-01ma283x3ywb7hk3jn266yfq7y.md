---
type: is
id: is-01ma283x3ywb7hk3jn266yfq7y
title: "PR #19 A1: Exclude repo-only tests from sdist and test unpacked sdist with pytest"
kind: bug
status: closed
priority: 2
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01ma283wpwyj9pa55v5n3zbswc
hold: null
hold_until: null
review: null
created_at: 2026-12-17T14:57:18.973Z
updated_at: 2026-12-17T15:00:28.241Z
started_at: 2026-12-17T14:57:20.354Z
closed_at: 2026-12-17T15:00:28.241Z
close_reason: "Fixed PR #19 Review A (A1, A2 at 77e33c5, CI 11/11 run 50082291409, publish rehearsal 50082275027) and merged PR #19 into master."
resolution: null
duplicate_of: null
---
PR #19 Review A A1 (pyproject.toml:94): sdist ships tests/test_verify_package.py without devtools/verify_package.py.
