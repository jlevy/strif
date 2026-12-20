---
type: is
id: is-01ma9eeqx8147sfht53gwaj145
title: "metaproc PR #141 A2 (Medium): process_liveness judges a zombie leader with live threads dead; strif's lock says alive"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
hold: null
hold_until: null
created_at: 2026-12-20T10:02:46.568Z
updated_at: 2026-12-20T11:01:58.357Z
started_at: 2026-12-20T10:03:34.929Z
closed_at: 2026-12-20T11:01:58.357Z
close_reason: "Fixed on metaproc #137, now at af07a7d1: F1 in 1532ce75; F2 and A2 (zombie leader) in 96c243a4; F3 and F4 in db5b4659; the CI flake in af07a7d1. Each fix has a regression test that failed before it. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7885418917 (A2 also at https://github.com/jlevy/metaproc/pull/141#issuecomment-7885419247). CI 4/4 green at af07a7d1 (run 50614212073)."
resolution: null
duplicate_of: null
---
Review A (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6429533174). src/metaproc/io/process_liveness.py:631; docs process_liveness.py:7-8, arch-runpool.md:481-482, arch-file-io-utilities.md:203, tests/test_mkdir_lock.py:57-58. strif rule 6.3: Linux state Z with num_threads > 1 is alive. Code owned by #137: fix there.
