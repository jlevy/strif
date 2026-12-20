---
type: is
id: is-01m9y0k6q9aw1fnjs177msgyan
title: Release strif v4.0.0 (tag & publish mkdir_lock + docs/mkdir-lock-reference.md)
kind: task
status: open
priority: 1
version: 3
labels: []
dependencies:
  - type: blocks
    target: is-01ma8d0s7ekde2jh8g0kgxjqag
created_at: 2026-12-15T23:28:53.992Z
updated_at: 2026-12-20T00:18:29.186Z
---
After jlevy/strif#17 merges to master:
1. Verify master CI is green and run local rehearsal (make check && make verify-package).
2. Tag v4.0.0 on master and push the tag (uv-dynamic-versioning derives 4.0.0 from the git tag and publish.yml builds, verifies, publishes to PyPI via OIDC, and creates the GitHub Release).
3. Curate v4.0.0 GitHub release notes covering mkdir_lock (mkdir_lock/v1.0 format & protocol with lock_info.json), docs/mkdir-lock-reference.md, and zero-dependency guarantees.
4. Smoke-test clean install from PyPI (uv run --isolated --no-project --with 'strif==4.0.0' ...).
5. Unblock downstream upgrades/references: jlevy/metaproc (mp-mkdt) and jlevy/tbd (tbd-rm6u) upgrading to/referencing strif >= 4.0.0.
