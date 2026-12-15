---
type: is
id: is-01m9vmdbk25nsyvkmfjtzy1hnm
title: "PR #18 B10: Reopening the same file defeats the descriptor guard"
kind: bug
status: closed
priority: 2
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9vmcefwy5c08qsvv85ycma6
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:17:30.560Z
updated_at: 2026-12-15T01:36:30.302Z
started_at: 2026-12-15T01:17:32.517Z
closed_at: 2026-12-15T01:36:30.302Z
close_reason: "fixed: in `f62ef5c` / `8078631`: added `probe_fd = os.dup(fd)` and `_is_same_open_file_description` (`fcntl` `O_NONBLOCK` toggle on POSIX, `samestat` on Windows) in `temp_output_file` so "
resolution: null
duplicate_of: null
---
PR #18 B10 (Medium) at src/strif/strif.py:1031
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4922763757
