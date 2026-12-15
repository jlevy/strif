---
type: is
id: is-01m9vg5yf253yvwvan3zcf7ae8
title: "PR #13 A7: Respect restrictive destination permissions by default"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01m9vg5s336fna69paj4p62f4h
review: null
created_at: 2026-12-15T00:03:33.473Z
updated_at: 2026-12-15T00:51:54.771Z
closed_at: 2026-12-15T00:51:54.771Z
close_reason: "fixed: in `93b9dbd` / `1fd7b25` (PR #18): `copyfile_atomic` now creates staged files on POSIX via `_open_for_mode(..., src_mode & 0o777)` (kernel masks by umask from byte 0), preserves na"
resolution: null
duplicate_of: null
---
PR #13 A7 (High) at src/strif/strif.py:812
Review: https://github.com/jlevy/strif/pull/13#pullrequestreview-6341661600
Thread: https://github.com/jlevy/strif/pull/13#discussion_r4921969450
