---
type: is
id: is-01ma8b1hta8g9be1yj0fv2rhna
title: "PR #17 M1: rule 6.2 trusts PID-namespace numbers across boots outside the initial namespace"
kind: bug
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma8aq0k58vjqh167enj6q83q
hold: null
hold_until: null
created_at: 2026-12-19T23:43:54.186Z
updated_at: 2026-12-20T00:05:01.046Z
started_at: 2026-12-19T23:44:01.201Z
closed_at: 2026-12-20T00:05:01.046Z
close_reason: Fixed in d4dd247 and 45d9e49 (head 45d9e49962e0a7f39d0ad92bc5e44c4191ce61b1); dispositions https://github.com/jlevy/strif/pull/17#issuecomment-7877127987; CI run 50556707984 11/11 green
resolution: null
duplicate_of: null
---
Medium. src/strif/dir_lock.py:827-846, :420-436; docs/mkdir-lock-reference.md:947-952, :347-357; README.md:472-479. Review: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427036297. Coordinator decision (tentative): option 1, apply the earlier-boot rule on Linux only in the initial PID namespace; document containers/WSL2 and the shared-PID-namespace consequence.
