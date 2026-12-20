---
type: is
id: is-01ma9htkq9av74c5egd5ejxxz6
title: "metaproc #137: test_mark_failed_synthetic flakes when a second boundary falls between attempt start and end"
kind: bug
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
created_at: 2026-12-20T11:01:41.224Z
updated_at: 2026-12-20T11:01:58.359Z
closed_at: 2026-12-20T11:01:58.359Z
close_reason: "Fixed on metaproc #137, now at af07a7d1: F1 in 1532ce75; F2 and A2 (zombie leader) in 96c243a4; F3 and F4 in db5b4659; the CI flake in af07a7d1. Each fix has a regression test that failed before it. Dispositions: https://github.com/jlevy/metaproc/pull/137#issuecomment-7885418917 (A2 also at https://github.com/jlevy/metaproc/pull/141#issuecomment-7885419247). CI 4/4 green at af07a7d1 (run 50614212073)."
resolution: null
duplicate_of: null
---
Found by CI on #137 at b59e838d (run 50612369694, test (3.14, c)): assert '2026-12-20T10:17:59' == '2026-12-20T10:17:58'. The test asserted completed_at == started_at, but start_attempt_at and end_attempt_at take two clock readings. Fix: assert the status carries the durable attempt's own start and end, under a clock that ticks a second per reading (old assertion fails there). Re-running CI was not an option: github-workflows is not granted for metaproc.
