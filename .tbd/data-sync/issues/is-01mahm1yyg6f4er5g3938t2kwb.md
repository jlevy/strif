---
type: is
id: is-01mahm1yyg6f4er5g3938t2kwb
title: "Stacked PR on #24: standalone NFS/SMB and multi-host lock test commands, with QA runbook"
kind: task
status: in_progress
priority: 1
version: 2
delegate: claude-code@vm
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T14:14:34.704Z
updated_at: 2026-12-23T14:30:04.635Z
started_at: 2026-12-23T14:30:04.634Z
---
User direction: every test is standalone and directly invokable; CI and release gates are optional automation that only call the same commands.

Scope:
1. Move the inline NFS and SMB server/mount setup out of .github/workflows/verify-network-fs.yml into a script that also runs by hand.
2. Add the multi-host VM suite, one command per scenario, plus the cross-host witness.
3. Add a QA runbook, usable on a real network drive too.
4. The slow multi-host suite stays out of standard CI and is included in the release gate.

Will not touch src/strif/mkdir_locking.py; defects found get their own beads.
