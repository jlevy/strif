---
type: is
id: is-01ma8evytsegrabzytbqrkrg9n
title: "PR #17 N3: CI never runs the two real-namespace tests and does not say why"
kind: task
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma8etbe3n725hrsq646s9tqj
hold: null
hold_until: null
created_at: 2026-12-20T00:50:45.209Z
updated_at: 2026-12-20T01:07:33.783Z
started_at: 2026-12-20T01:07:29.332Z
closed_at: 2026-12-20T01:07:33.783Z
close_reason: "fixed in 462e2b2 and d9d34f4: Linux CI jobs set kernel.apparmor_restrict_unprivileged_userns=0 (was 1), check unshare, set STRIF_REQUIRE_NAMESPACE_TESTS=1; pytest -rs; run 50562610023: both namespace tests ran on all 5 Ubuntu jobs (372 passed, 3 skipped). https://github.com/jlevy/strif/pull/17#issuecomment-7877968590"
resolution: null
duplicate_of: null
---
Low. tests/test_dir_lock.py:5833-5835, :5853-5854; .github/workflows/ci.yml:133. Review N, PR #17: https://github.com/jlevy/strif/pull/17#pullrequestreview-6427388442. Related: strif-bvh8. Fix: -rs; lift AppArmor userns restriction on Linux jobs.
