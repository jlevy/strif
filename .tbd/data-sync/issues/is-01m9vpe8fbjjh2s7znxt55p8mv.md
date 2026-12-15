---
type: is
id: is-01m9vpe8fbjjh2s7znxt55p8mv
title: "PR #18 C1: Backup rotation can destroy the file being restored"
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
created_at: 2026-12-15T01:52:57.290Z
updated_at: 2026-12-15T02:18:04.594Z
started_at: 2026-12-15T01:52:58.332Z
closed_at: 2026-12-15T02:18:04.594Z
close_reason: "fixed: in `b800fea` / `805a17a`: strengthened `_paths_overlap` (with `_has_ancestor_with_stat`) to reject backup paths that contain `src_path` (including symlinked parent aliases and case"
resolution: null
duplicate_of: null
---
PR #18 C1 (Blocker) at src/strif/strif.py:919
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342916483
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4923056929
