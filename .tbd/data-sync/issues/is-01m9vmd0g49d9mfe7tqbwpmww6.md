---
type: is
id: is-01m9vmd0g49d9mfe7tqbwpmww6
title: "PR #18 B6: A named pipe can hang a copy indefinitely"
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
created_at: 2026-12-15T01:17:19.234Z
updated_at: 2026-12-15T01:36:14.882Z
started_at: 2026-12-15T01:17:21.559Z
closed_at: 2026-12-15T01:36:14.882Z
close_reason: "fixed: in `f62ef5c` / `8078631`: rejected FIFOs and sockets (including followed symlinks to FIFOs) via `stat.S_ISFIFO`/`stat.S_ISSOCK` raising `shutil.SpecialFileError` before opening in "
resolution: null
duplicate_of: null
---
PR #18 B6 (High) at src/strif/strif.py:1084
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763730
