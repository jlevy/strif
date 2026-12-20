---
type: is
id: is-01ma9eeqx8147sfht53gwaj145
title: "metaproc PR #141 A2 (Medium): process_liveness judges a zombie leader with live threads dead; strif's lock says alive"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
hold: null
hold_until: null
created_at: 2026-12-20T10:02:46.568Z
updated_at: 2026-12-20T10:03:34.930Z
started_at: 2026-12-20T10:03:34.929Z
---
Review A (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6429533174). src/metaproc/io/process_liveness.py:631; docs process_liveness.py:7-8, arch-runpool.md:481-482, arch-file-io-utilities.md:203, tests/test_mkdir_lock.py:57-58. strif rule 6.3: Linux state Z with num_threads > 1 is alive. Code owned by #137: fix there.
