---
type: is
id: is-01m9wm0gy6y1fkfs251yd91kw9
title: "PR #18 G5: copy_to_backup() of file masks mode with umask and drops xattrs"
kind: bug
status: closed
priority: 3
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01m9wm09as1ctrsyynxdx8dr8t
hold: null
hold_until: null
review: null
created_at: 2026-12-15T10:29:44.514Z
updated_at: 2026-12-15T11:17:24.069Z
started_at: 2026-12-15T10:29:46.067Z
closed_at: 2026-12-15T11:17:24.069Z
close_reason: Fixed at d3df680 (CI run 49526446592, publish rehearsal 49526612648).
resolution: null
duplicate_of: null
---
PR #18 · Review G (https://github.com/jlevy/strif/pull/18#pullrequestreview-6343882827)
Severity: Low
Location: src/strif/strif.py:1440

copy_to_backup() of file masks mode with umask and drops xattrs
