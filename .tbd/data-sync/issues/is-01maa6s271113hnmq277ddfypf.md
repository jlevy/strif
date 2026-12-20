---
type: is
id: is-01maa6s271113hnmq277ddfypf
title: "metaproc PR #141 E1: a .venv in or above the cwd runs regardless of flags; docs and tests do not say why cd ~"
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
created_at: 2026-12-20T17:07:50.625Z
updated_at: 2026-12-20T17:40:27.716Z
started_at: 2026-12-20T17:08:05.123Z
closed_at: 2026-12-20T17:40:27.716Z
close_reason: "Fixed in jlevy/metaproc#141 10f5fee1; dispositions https://github.com/jlevy/metaproc/pull/141#issuecomment-7891368745; CI run 50657449475: lint and tests green, distribution fails only on strif rc1 not on PyPI"
resolution: null
duplicate_of: null
---
Low, review E on metaproc PR #141 (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6431316079). Refs: src/metaproc/docs/arch-file-io-utilities.md:251-255, metaproc-operator-reference.md:589-593, tests/test_lock_recovery_docs.py:241-257.
