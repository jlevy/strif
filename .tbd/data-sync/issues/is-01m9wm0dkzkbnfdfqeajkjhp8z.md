---
type: is
id: is-01m9wm0dkzkbnfdfqeajkjhp8z
title: "PR #18 G3: Identity check defeated by ext4 inode-number reuse"
kind: bug
status: closed
priority: 1
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01m9wm09as1ctrsyynxdx8dr8t
hold: null
hold_until: null
review: null
created_at: 2026-12-15T10:29:41.090Z
updated_at: 2026-12-15T11:17:23.536Z
started_at: 2026-12-15T10:29:42.593Z
closed_at: 2026-12-15T11:17:23.536Z
close_reason: Declined under documented Concurrency & Atomicity Contract at d3df680 (per owner decision / F19).
resolution: null
duplicate_of: null
---
PR #18 · Review G (https://github.com/jlevy/strif/pull/18#pullrequestreview-6343882827)
Severity: High
Location: src/strif/strif.py:638

Identity check defeated by ext4 inode-number reuse
