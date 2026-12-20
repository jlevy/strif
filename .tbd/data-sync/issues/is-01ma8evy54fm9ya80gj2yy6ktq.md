---
type: is
id: is-01ma8evy54fm9ya80gj2yy6ktq
title: "PR #17 N2: namespace test driver can read holder's ready token before it is written"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma8etbe3n725hrsq646s9tqj
hold: null
hold_until: null
created_at: 2026-12-20T00:50:44.515Z
updated_at: 2026-12-20T01:07:33.132Z
started_at: 2026-12-20T01:07:28.627Z
closed_at: 2026-12-20T01:07:33.132Z
close_reason: "fixed in d9d34f4: holder writes <ready>.partial and os.replace()s it onto ready; reviewer race harness 1,500 dead-reboot scenarios, 0 driver crashes (was 3/1,141). https://github.com/jlevy/strif/pull/17#issuecomment-7877968590"
resolution: null
duplicate_of: null
---
Low. tests/test_dir_lock.py:5742, :5797-5799, :5816. Review N, PR #17: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427388442. Fix: temp file + os.replace in _NS_HOLDER_SCRIPT.
