---
type: is
id: is-01m9vmd37qpzpzdcwdph6bwcw9
title: "PR #18 B7: Template validation can allocate a huge sample"
kind: bug
status: closed
priority: 1
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9vmcefwy5c08qsvv85ycma6
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:17:22.037Z
updated_at: 2026-12-15T01:36:19.196Z
started_at: 2026-12-15T01:17:24.670Z
closed_at: 2026-12-15T01:36:19.196Z
close_reason: "fixed: in `f62ef5c` / `8078631`: added `_bound_format_spec_for_validation` clamping width/precision digit runs before calling `format()` during both static and expanded nested validation "
resolution: null
duplicate_of: null
---
PR #18 B7 (High) at src/strif/string_template.py:208
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763738
