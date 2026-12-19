---
type: is
id: is-01ma7ztj2xa7vwdm376n91fgfg
title: "metaproc PR #138 C1: slot from earlier boot/host/pidns never reclaimed and listed alive (stack-level, owned by #137; same as #137 D2)"
kind: bug
status: in_progress
priority: 1
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
hold: null
hold_until: null
created_at: 2026-12-19T20:27:50.748Z
updated_at: 2026-12-19T20:28:08.974Z
started_at: 2026-12-19T20:28:08.974Z
---
High, stack-level, owning layer #137. jlevy/metaproc PR #138 review C (https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6426023484). process_liveness.py:248-266; host_admission.py:1950-1952,2013-2014,154-157; docs/arch-runpool.md:459-460. Fixed with #137 D2.
