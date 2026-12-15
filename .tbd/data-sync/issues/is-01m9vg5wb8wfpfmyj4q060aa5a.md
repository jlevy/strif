---
type: is
id: is-01m9vg5wb8wfpfmyj4q060aa5a
title: "PR #13 A3: Honor no-clobber semantics through cross-device publication"
kind: bug
status: closed
priority: 0
version: 2
labels: []
dependencies: []
parent_id: is-01m9vg5s336fna69paj4p62f4h
review: null
created_at: 2026-12-15T00:03:31.301Z
updated_at: 2026-12-15T00:51:44.686Z
closed_at: 2026-12-15T00:51:44.686Z
close_reason: "fixed: in `93b9dbd` / `1fd7b25` (PR #18): removed `force=True` on cross-device `move_file(..., keep_backup=False)` and added `_publish_no_clobber` (atomic `os.link`/`os.symlink` and non-d"
resolution: null
duplicate_of: null
---
PR #13 A3 (Blocker) at src/strif/strif.py:551
Review: https://github.com/jlevy/strif/pull/13#pullrequestreview-6341661600
Thread: https://github.com/jlevy/strif/pull/13#discussion_r4921969406
