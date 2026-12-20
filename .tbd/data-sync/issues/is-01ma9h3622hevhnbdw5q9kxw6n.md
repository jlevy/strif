---
type: is
id: is-01ma9h3622hevhnbdw5q9kxw6n
title: "PR #17 O1: running-holder timeout message says wait when waiting cannot help; denied reclaim blamed on timeout"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9h1mdsfjcfsgp4f4ete342
hold: null
hold_until: null
created_at: 2026-12-20T10:48:53.570Z
updated_at: 2026-12-20T11:16:05.299Z
started_at: 2026-12-20T10:49:01.331Z
closed_at: 2026-12-20T11:16:05.299Z
close_reason: "Fixed in 767437f/729ef45/987fb7c on PR #17 (head 987fb7c); confirmed by new tests; CI run 50617650553 green; dispositions https://github.com/jlevy/strif/pull/17#issuecomment-7885644455"
resolution: null
duplicate_of: null
---
dir_lock.py _format_timeout_message/_timeout_err; reference Operator Recovery/Choosing Timeouts; tests/test_dir_lock.py:270-285. Review O (Low), PR #17: https://github.com/jlevy/strif/pull/17#pullrequestreview-6429727352
