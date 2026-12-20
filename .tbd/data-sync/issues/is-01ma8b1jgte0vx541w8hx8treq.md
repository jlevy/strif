---
type: is
id: is-01ma8b1jgte0vx541w8hx8treq
title: "PR #17 M2: Windows fsync tolerance never matches (_commit reports EBADF)"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma8aq0k58vjqh167enj6q83q
hold: null
hold_until: null
created_at: 2026-12-19T23:43:54.906Z
updated_at: 2026-12-20T00:05:01.051Z
started_at: 2026-12-19T23:44:01.847Z
closed_at: 2026-12-20T00:05:01.051Z
close_reason: Fixed in d4dd247 and 45d9e49 (head 45d9e49962e0a7f39d0ad92bc5e44c4191ce61b1); dispositions https://github.com/jlevy/strif/pull/17#issuecomment-7877127987; CI run 50556707984 11/11 green
resolution: null
duplicate_of: null
---
Low. src/strif/dir_lock.py:2007-2018; docs/mkdir-lock-reference.md:759-762; tests/test_dir_lock.py:5872-5878. Review: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427036297. Coordinator decision: fix; tolerate the real Windows error for a volume that refuses a flush.
