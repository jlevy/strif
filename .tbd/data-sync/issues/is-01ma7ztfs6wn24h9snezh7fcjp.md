---
type: is
id: is-01ma7ztfs6wn24h9snezh7fcjp
title: "metaproc PR #137 D5: inconsistent rule for corrupt owner_pid fields; test only covers remote host"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
hold: null
hold_until: null
created_at: 2026-12-19T20:27:48.389Z
updated_at: 2026-12-19T21:33:12.490Z
started_at: 2026-12-19T20:28:06.708Z
closed_at: 2026-12-19T21:33:12.490Z
close_reason: "Review D on jlevy/metaproc#137 addressed: D1-D5 and D7 fixed in 694f02e and 5a73872 (head 5a738724), D6 fixed by #138's single-rename slot publish. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7874982466. CI run 50539642205 4/4 green."
resolution: null
duplicate_of: null
---
Low. jlevy/metaproc PR #137 review D (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6426149392). host_admission.py:487-491,1057-1069; process_liveness.py:270-275; orchestrator_lease.py:140; tests/test_runpool_host_admission.py:608-624.
