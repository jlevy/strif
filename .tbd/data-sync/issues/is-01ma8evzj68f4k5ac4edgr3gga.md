---
type: is
id: is-01ma8evzj68f4k5ac4edgr3gga
title: "PR #17 N4: a Windows flush error can be classified as a vanished stage"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma8etbe3n725hrsq646s9tqj
hold: null
hold_until: null
created_at: 2026-12-20T00:50:45.958Z
updated_at: 2026-12-20T01:07:35.131Z
started_at: 2026-12-20T01:07:29.996Z
closed_at: 2026-12-20T01:07:35.130Z
close_reason: "fixed in d9d34f4 and 87f15a9: only stage mkdir, record create and final lstat raise _StageVanishedError; flush/close errors propagate whatever their class; test_flush_error_is_never_taken_for_a_vanished_stage (6 cases, all timed out at 45d9e49). https://github.com/jlevy/strif/pull/17#issuecomment-7877968590"
resolution: null
duplicate_of: null
---
Low suggestion. src/strif/dir_lock.py:2071, :2684-2687; docs/mkdir-lock-reference.md:817-818. Review N, PR #17: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427388442.
