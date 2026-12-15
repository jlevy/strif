---
type: is
id: is-01m9vmchbyptgbrzebd2ew3zbe
title: "PR #18 B1: A late writer can still lose its file with keep_backup=False"
kind: bug
status: closed
priority: 0
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9vmcefwy5c08qsvv85ycma6
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:17:03.741Z
updated_at: 2026-12-15T01:35:57.484Z
started_at: 2026-12-15T01:17:05.504Z
closed_at: 2026-12-15T01:35:57.483Z
close_reason: "fixed: in `f62ef5c` / `8078631`: replaced POSIX `os.rename()` fallbacks in `_publish_no_clobber` with kernel-atomic `_rename_noreplace_posix` (`renameatx_np(..., RENAME_EXCL)` on macOS, `"
resolution: null
duplicate_of: null
---
PR #18 B1 (Blocker) at src/strif/strif.py:601
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763692
