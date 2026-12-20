---
type: is
id: is-01ma8c9v4cdz02g8kx2pf4echx
title: "strif#17: the real-namespace lock tests (unshare) skip on GitHub Linux runners; find a way to run them in CI (sudo unshare, or a privileged step) so rule 6.2 is exercised"
kind: task
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
hold: null
hold_until: null
created_at: 2026-12-20T00:05:54.443Z
updated_at: 2026-12-20T01:07:34.434Z
started_at: 2026-12-20T01:07:31.817Z
closed_at: 2026-12-20T01:07:34.434Z
close_reason: "done by PR #17 N3 (462e2b2): the real-namespace tests run on all five Ubuntu CI jobs in run 50562610023, required via STRIF_REQUIRE_NAMESPACE_TESTS=1 after lifting Ubuntu's AppArmor userns restriction. https://github.com/jlevy/strif/pull/17#issuecomment-7877968590"
resolution: null
duplicate_of: null
---
