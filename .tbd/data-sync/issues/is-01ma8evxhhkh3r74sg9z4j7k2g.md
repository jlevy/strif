---
type: is
id: is-01ma8evxhhkh3r74sg9z4j7k2g
title: "PR #17 N1: rule 6.2 takes any non-boot: string as an exact boot id, so this boot written another way proves a live owner dead"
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
created_at: 2026-12-20T00:50:43.889Z
updated_at: 2026-12-20T01:07:32.474Z
started_at: 2026-12-20T01:07:27.973Z
closed_at: 2026-12-20T01:07:32.474Z
close_reason: "fixed in d9d34f4 and 87f15a9 (option 2): rule 6.2 takes only canonical kernel boot ids (Linux lower-case, macOS upper-case hyphenated UUID); tests test_earlier_boot_rule_takes_only_canonical_kernel_boot_ids, test_this_boot_written_another_way_never_proves_a_live_owner_dead, test_local_boot_id_is_in_the_canonical_form_rule_6_2_takes; CI run 50562610023 green. https://github.com/jlevy/strif/pull/17#issuecomment-7877968590"
resolution: null
duplicate_of: null
---
Low. src/strif/dir_lock.py:463-465; docs/mkdir-lock-reference.md:1002-1006, :678. Review N, PR #17: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427388442. Decision: option 2 (spec + reader shape check; canonical forms only).
