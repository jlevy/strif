---
type: is
id: is-01m9vpe9ntehp2m5sr5ak6dp5f
title: "PR #18 C2: Source cleanup can unlink another writer's file"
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
created_at: 2026-12-15T01:52:58.553Z
updated_at: 2026-12-15T02:18:09.186Z
started_at: 2026-12-15T01:52:59.868Z
closed_at: 2026-12-15T02:18:09.186Z
close_reason: "fixed: in `b800fea` / `805a17a` / `d0e7b3a`: switched `_publish_no_clobber` to try atomic `_rename_noreplace_posix` (and Windows `os.rename`) first for single-step no-unlink moves, and ro"
resolution: null
duplicate_of: null
---
PR #18 C2 (Blocker) at src/strif/strif.py:960
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342916483
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4923056938
