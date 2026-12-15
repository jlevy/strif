---
type: is
id: is-01m9vmctrnj1c3r9e5q5y28ah1
title: "PR #18 B4: Cross-device cleanup can recursively delete a new source entry"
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
created_at: 2026-12-15T01:17:13.342Z
updated_at: 2026-12-15T01:36:06.621Z
started_at: 2026-12-15T01:17:16.471Z
closed_at: 2026-12-15T01:36:06.621Z
close_reason: "fixed: in `f62ef5c` / `8078631` / `f668884`: replaced cross-device `rmtree_or_file(src_path)` with identity-verified `_remove_moved_source(src_path, orig_stat)` (`samestat` + `S_IFMT` gua"
resolution: null
duplicate_of: null
---
PR #18 B4 (Blocker) at src/strif/strif.py:835
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763722
