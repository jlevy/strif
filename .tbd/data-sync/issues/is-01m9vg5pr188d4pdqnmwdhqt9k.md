---
type: is
id: is-01m9vg5pr188d4pdqnmwdhqt9k
title: "PR #12 A1: Restrict both release jobs to tag pushes"
kind: bug
status: closed
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01m9vg5nnjpa7ymt347szx6zfr
review: null
created_at: 2026-12-15T00:03:25.559Z
updated_at: 2026-12-15T00:51:24.670Z
closed_at: 2026-12-15T00:51:24.670Z
close_reason: "fixed: in `05fff1e` (PR #18): gated both `publish-pypi` and `github-release` in `.github/workflows/publish.yml` on `github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')` s"
resolution: null
duplicate_of: null
---
PR #12 A1 (High) at .github/workflows/publish.yml:88
Review: https://github.com/jlevy/strif/pull/12#pullrequestreview-6341638584
Thread: https://github.com/jlevy/strif/pull/12#discussion_r4921949369
