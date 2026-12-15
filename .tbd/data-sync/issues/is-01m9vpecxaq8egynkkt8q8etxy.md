---
type: is
id: is-01m9vpecxaq8egynkkt8q8etxy
title: "PR #18 C4: Failed publication can erase a concurrent backup"
kind: bug
status: closed
priority: 0
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9vpe6zy8vsf9k2g99bajhfx
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:53:01.864Z
updated_at: 2026-12-15T02:18:16.368Z
started_at: 2026-12-15T01:53:02.987Z
closed_at: 2026-12-15T02:18:16.368Z
close_reason: "fixed: in `b800fea` / `805a17a` / `d0e7b3a`: updated `_rollback_hardlinked_backup`, `_rollback_moved_backup`, and `_restore_displaced` to claim and verify `installed_stat` identity before"
resolution: null
duplicate_of: null
---
PR #18 C4 (Blocker) at src/strif/strif.py:617
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342916483
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4923056954
