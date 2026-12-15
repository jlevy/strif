---
type: is
id: is-01m9vpeb5dc5rm9psc8z4sdk9n
title: "PR #18 C3: Cross-device cleanup deletes children added after the copy"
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
created_at: 2026-12-15T01:53:00.076Z
updated_at: 2026-12-15T02:18:13.025Z
started_at: 2026-12-15T01:53:01.589Z
closed_at: 2026-12-15T02:18:13.025Z
close_reason: "fixed: in `b800fea` / `805a17a`: added manifest-tracked `_stage_dir_with_manifest` (recording copied `fstat`/`lstat` identities) and `_remove_copied_dir_entries` (claiming/unlinking only "
resolution: null
duplicate_of: null
---
PR #18 C3 (Blocker) at src/strif/strif.py:987
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342916483
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4923056945
