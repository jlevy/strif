---
type: is
id: is-01m9vmd67pdfzs3ccvvdz57gs3
title: "PR #18 B8: Hard-link aliases leave extra names behind"
kind: bug
status: closed
priority: 2
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9vmcefwy5c08qsvv85ycma6
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:17:25.037Z
updated_at: 2026-12-15T01:36:22.735Z
started_at: 2026-12-15T01:17:27.519Z
closed_at: 2026-12-15T01:36:22.735Z
close_reason: "fixed: in `f62ef5c` / `8078631`: handled hard-link aliases in `move_file` and `_move_file_same_device` (skipping `.bak_tmp` when `backup_path` already links `dest_path`'s inode, and clean"
resolution: null
duplicate_of: null
---
PR #18 B8 (Medium) at src/strif/strif.py:668
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763741
