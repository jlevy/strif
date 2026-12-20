---
type: is
id: is-01ma8ew09qfssbd5sckf597740
title: "PR #17 N5: rule 6.2 generic host list lacks (none); rule text lacks non-empty host"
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
created_at: 2026-12-20T00:50:46.710Z
updated_at: 2026-12-20T01:07:35.838Z
started_at: 2026-12-20T01:07:30.595Z
closed_at: 2026-12-20T01:07:35.838Z
close_reason: "fixed in d9d34f4 and 87f15a9: (none) added to generic host names, non-empty host required in code and rule 6.2 text; test_earlier_boot_rule_needs_a_specific_host_name. https://github.com/jlevy/strif/pull/17#issuecomment-7877968590"
resolution: null
duplicate_of: null
---
Low suggestion. src/strif/dir_lock.py:177-179, :459, :850; docs/mkdir-lock-reference.md:1002, :1012-1014. Review N, PR #17: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427388442.
