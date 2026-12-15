---
type: is
id: is-01m9vpee68ap89f5220rf96zxk
title: "PR #18 C5: The native rename silently truncates a path at NUL"
kind: bug
status: closed
priority: 1
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9vpe6zy8vsf9k2g99bajhfx
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:53:03.174Z
updated_at: 2026-12-15T02:18:27.419Z
started_at: 2026-12-15T01:53:04.612Z
closed_at: 2026-12-15T02:18:27.419Z
close_reason: "fixed: in `b800fea` / `805a17a`: added `_validate_no_nul` before any `stat`/`mkdir` in `move_file`, `atomic_output_file`, `move_to_backup`, `copy_to_backup`, and `_rename_noreplace_nt`, p"
resolution: null
duplicate_of: null
---
PR #18 C5 (High) at src/strif/strif.py:502
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342916483
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4923056960
