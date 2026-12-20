---
type: is
id: is-01maa2e122dzeatmwy5y7qfhjx
title: "PR #137 I1: kill follows a symlinked run directory"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01ma9z1dteqv7rp2hp4e6zsg8g
created_at: 2026-12-20T15:51:54.689Z
updated_at: 2026-12-20T15:57:08.065Z
closed_at: 2026-12-20T15:57:08.065Z
close_reason: "Fixed in jlevy/metaproc 61d1fb6f (PR #137, review I: I1-I7, I7 implemented). Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7889743702. CI run 50643808676: 4/4 green."
resolution: null
duplicate_of: null
---
Medium. src/metaproc/runpool/kill.py:88-101 (RunDirectory opens run_dir without O_NOFOLLOW); docs metaproc-operator-reference.md:1503. Review https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6430796580
