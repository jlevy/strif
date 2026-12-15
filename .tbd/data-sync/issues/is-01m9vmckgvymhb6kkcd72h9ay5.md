---
type: is
id: is-01m9vmckgvymhb6kkcd72h9ay5
title: "PR #18 B2: A directory move can remove its own published copy"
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
created_at: 2026-12-15T01:17:05.931Z
updated_at: 2026-12-15T01:36:00.232Z
started_at: 2026-12-15T01:17:08.911Z
closed_at: 2026-12-15T01:36:00.232Z
close_reason: "fixed: in `f62ef5c` / `8078631`: added pre-mutation self-containment check (`dest_path.parent.resolve(strict=False).is_relative_to(src_path.resolve())`) rejecting moving a real directory "
resolution: null
duplicate_of: null
---
PR #18 B2 (Blocker) at src/strif/strif.py:814
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763701
