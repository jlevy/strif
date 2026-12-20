---
type: is
id: is-01maa6s59hbwrwzse23np1z6ag
title: "metaproc PR #141 E4: splitlines() treats U+0085/U+2028/U+2029 as line ends"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01maa58cemn9s8fkqq4zzghfzg
hold: null
hold_until: null
created_at: 2026-12-20T17:07:53.777Z
updated_at: 2026-12-20T17:40:27.729Z
started_at: 2026-12-20T17:08:08.160Z
closed_at: 2026-12-20T17:40:27.729Z
close_reason: "Fixed in jlevy/metaproc#141 10f5fee1; dispositions https://github.com/jlevy/metaproc/pull/141#issuecomment-7891368745; CI run 50657449475: lint and tests green, distribution fails only on strif rc1 not on PyPI"
resolution: null
duplicate_of: null
---
Suggestion, review E on metaproc PR #141 (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6431316079). Refs: devtools/check_supply_chain.py:213.
