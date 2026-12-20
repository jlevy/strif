---
type: is
id: is-01maa2e5ptwdvfxvwkk4eds4h1
title: "PR #137 I6: out-of-range PID and unwritable .state end kill in a traceback"
kind: bug
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma9z1dteqv7rp2hp4e6zsg8g
created_at: 2026-12-20T15:51:59.450Z
updated_at: 2026-12-20T15:57:08.091Z
closed_at: 2026-12-20T15:57:08.091Z
close_reason: "Fixed in jlevy/metaproc 61d1fb6f (PR #137, review I: I1-I7, I7 implemented). Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7889743702. CI run 50643808676: 4/4 green."
resolution: null
duplicate_of: null
---
Low (pre-existing). runpool/kill.py:420-427, :251-284. Review https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6430796580
