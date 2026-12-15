---
type: is
id: is-01m9vg5zk00w48zfdwb5ms9js5
title: "PR #13 A9: Preserve the original codec error in mode-aware writes"
kind: bug
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01m9vg5s336fna69paj4p62f4h
review: null
created_at: 2026-12-15T00:03:34.596Z
updated_at: 2026-12-15T00:51:59.799Z
closed_at: 2026-12-15T00:51:59.799Z
close_reason: "fixed: in `93b9dbd` / `1fd7b25` (PR #18): `_open_for_mode` now uses `open(..., opener=_opener)` so descriptor ownership stays inside one `open()` call without double-close `EBADF` masking"
resolution: null
duplicate_of: null
---
PR #13 A9 (Medium) at src/strif/strif.py:666
Review: https://github.com/jlevy/strif/pull/13#pullrequestreview-6341661600
Thread: https://github.com/jlevy/strif/pull/13#discussion_r4921969468
