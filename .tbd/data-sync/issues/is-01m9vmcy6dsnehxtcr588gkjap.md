---
type: is
id: is-01m9vmcy6dsnehxtcr588gkjap
title: "PR #18 B5: A same-device backup can fail after consuming the source"
kind: bug
status: closed
priority: 1
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9vmcefwy5c08qsvv85ycma6
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:17:16.875Z
updated_at: 2026-12-15T01:36:11.170Z
started_at: 2026-12-15T01:17:18.826Z
closed_at: 2026-12-15T01:36:11.170Z
close_reason: "fixed: in `f62ef5c` / `8078631`: reordered `_move_file_same_device` so backup publication (`bak_tmp.replace(backup_path)` / `dest_path.replace(backup_path)`) completes before consuming `s"
resolution: null
duplicate_of: null
---
PR #18 B5 (High) at src/strif/strif.py:681
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763727
