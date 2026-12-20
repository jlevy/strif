---
type: is
id: is-01ma9h3622hevhnbdw5q9kxw6n
title: "PR #17 O1: running-holder timeout message says wait when waiting cannot help; denied reclaim blamed on timeout"
kind: bug
status: in_progress
priority: 3
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9h1mdsfjcfsgp4f4ete342
hold: null
hold_until: null
created_at: 2026-12-20T10:48:53.570Z
updated_at: 2026-12-20T10:49:01.331Z
started_at: 2026-12-20T10:49:01.331Z
---
dir_lock.py _format_timeout_message/_timeout_err; reference Operator Recovery/Choosing Timeouts; tests/test_dir_lock.py:270-285. Review O (Low), PR #17: https://github.com/jlevy/strif/pull/17#pullrequestreview-6429727352
