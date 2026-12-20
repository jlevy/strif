---
type: is
id: is-01ma9eez5bp29k5wa8cvyw91gn
title: "metaproc PR #141 A8 (Low): supply-chain record misstates strif 3.1.0's Python floor"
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
created_at: 2026-12-20T10:02:53.994Z
updated_at: 2026-12-20T11:02:01.225Z
started_at: 2026-12-20T11:01:42.542Z
closed_at: 2026-12-20T11:02:01.225Z
close_reason: "Fixed on metaproc #141, now at 942b6d39: A3 parity test in 243dff4d; A5 resume-daemon tests in 9392d18b; A6 conditional V-B hint in 2ddd73ec; A4, A7 and A9 docs and changelog in 1f8efd30 (A9's recovery command verified against a held lock); A8 Python floor in 70a64792; A10 smoke stderr in 942b6d39. Dispositions: https://github.com/jlevy/metaproc/pull/141#issuecomment-7885419247. CI at 942b6d39 (run 50615890062): lint and both test jobs pass; distribution fails only because strif 4.0.0rc1 is not on PyPI, and uv's reason is now in the log."
resolution: null
duplicate_of: null
---
Review A (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6429533174). SUPPLY-CHAIN-SECURITY.md:55-57: 3.1.0 declares >=3.10,<4.0; the floor rises to 3.11.
