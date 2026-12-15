---
type: is
id: is-01m9wkzjn3yz5z5ydc1z5npyqh
title: "PR #18 F8: Pushed v* tag publishes without master ancestor check or environment: pypi approval boundary"
kind: task
status: open
priority: 2
version: 3
delegate: antigravity-7bc8be6f@spud10.local
labels: []
dependencies: []
parent_id: is-01m9wkz61qnjb8dzktn9k5j49w
hold: null
hold_until: null
created_at: 2026-12-15T10:29:13.503Z
updated_at: 2026-12-15T11:17:11.954Z
started_at: 2026-12-15T10:29:14.858Z
---
PR #18 · Review F (https://github.com/jlevy/strif/pull/18#pullrequestreview-6343827293)
Severity: Medium · Location: .github/workflows/publish.yml:91

master ancestor check added in d3df680. Remaining deferred work: configure a GitHub `pypi` deployment environment (required reviewer + v* tag rule), update PyPI Trusted Publisher on pypi.org to require `environment: pypi`, add `environment: pypi` to `publish-pypi` in `.github/workflows/publish.yml`, and enable repo branch/tag rulesets.
