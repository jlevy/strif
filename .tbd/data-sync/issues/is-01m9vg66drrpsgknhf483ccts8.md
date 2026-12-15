---
type: is
id: is-01m9vg66drrpsgknhf483ccts8
title: "PR #15 A4: Start the recursive chmod test with the requested bit clear"
kind: bug
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01m9vg63xv77fzp2yc642qndfk
review: null
created_at: 2026-12-15T00:03:41.623Z
updated_at: 2026-12-15T00:52:28.369Z
closed_at: 2026-12-15T00:52:28.369Z
close_reason: "fixed: in `1fd7b25` (PR #18): `test_chmod_native` starts recursive child at `0o200` (asserting `0o400` unset before `u+r`) and uses `monkeypatch.chdir(tmp_path)` with relative `Path('-lea"
resolution: null
duplicate_of: null
---
PR #15 A4 (Medium) at tests/test_files.py:438
Review: https://github.com/jlevy/strif/pull/15#pullrequestreview-6341680545
Thread: https://github.com/jlevy/strif/pull/15#discussion_r4921985844
