---
type: is
id: is-01m9vg603xwyrtsyd6mbmxgmmt
title: "PR #13 A10: Keep derived template state out of the serialized contract"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01m9vg5s336fna69paj4p62f4h
review: null
created_at: 2026-12-15T00:03:35.159Z
updated_at: 2026-12-15T00:52:02.327Z
closed_at: 2026-12-15T00:52:02.327Z
close_reason: "fixed: in `93b9dbd` / `1fd7b25` (PR #18): removed `_field_types_cache` dataclass field from `StringTemplate`, derived field types dynamically, and added `__setstate__` revalidation for v3"
resolution: null
duplicate_of: null
---
PR #13 A10 (High) at src/strif/string_template.py:76
Review: https://github.com/jlevy/strif/pull/13#pullrequestreview-6341661600
Thread: https://github.com/jlevy/strif/pull/13#discussion_r4921969481
