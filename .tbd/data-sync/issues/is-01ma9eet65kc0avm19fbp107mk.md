---
type: is
id: is-01ma9eet65kc0avm19fbp107mk
title: "metaproc PR #141 A4 (Medium): two docs still tell operators to delete a stuck lock directory"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
created_at: 2026-12-20T10:02:48.901Z
updated_at: 2026-12-20T10:02:48.901Z
---
Review A (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6429533174). src/metaproc/docs/arch-authentication.md:1453-1458; src/metaproc/docs/arch-runpool.md:529-530. Use token-bound release_mkdir_lock(path, token=...), never rm -r.
