---
type: is
id: is-01m9vmcpykbtm9m5zx6w49keta
title: "PR #18 B3: Rollback can unlink a competing writer's replacement"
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
created_at: 2026-12-15T01:17:09.446Z
updated_at: 2026-12-15T01:36:03.398Z
started_at: 2026-12-15T01:17:12.805Z
closed_at: 2026-12-15T01:36:03.398Z
close_reason: "fixed: in `f62ef5c` / `8078631`: treated `os.link()` / `os.symlink()` publication in `_publish_no_clobber` as the commit point and removed post-commit `os.unlink(dest)` rollback so a fail"
resolution: null
duplicate_of: null
---
PR #18 B3 (Blocker) at src/strif/strif.py:615
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763711
