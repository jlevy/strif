---
type: is
id: is-01mahm1yyg6f4er5g3938t2kwb
title: "Stacked PR on #24: standalone NFS/SMB and multi-host lock test commands, with QA runbook"
kind: task
status: closed
priority: 1
version: 4
delegate: claude-code@vm
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T14:14:34.704Z
updated_at: 2026-12-23T19:26:29.966Z
started_at: 2026-12-23T14:30:04.634Z
closed_at: 2026-12-23T19:26:29.966Z
close_reason: "Delivered in PR #25 (1c3523c, CI green): standalone loopback nfs/smb/disks, stale-cache fuzzer, multi-host lab (13/13 at c822e72), witness, runbook, release gate."
resolution: null
duplicate_of: null
---
User direction: every test is standalone and directly invokable; CI and release gates are optional automation that only call the same commands.

Scope:
1. Move the inline NFS and SMB server/mount setup out of .github/workflows/verify-network-fs.yml into a script that also runs by hand.
2. Add the multi-host VM suite, one command per scenario, plus the cross-host witness.
3. Add a QA runbook, usable on a real network drive too.
4. The slow multi-host suite stays out of standard CI and is included in the release gate.

Will not touch src/strif/mkdir_locking.py; defects found get their own beads.

## Notes

Owner: Claude Code Cloud session. PR: https://github.com/jlevy/strif/pull/25 (branch claude/festive-gauss-5xyi5d), formal GitHub stack 26 on top of PR 24.

Tests, docs and workflow only; src/ is unchanged, so it should not conflict with fixes on feat/mkdir-lock-v1. If that branch moves, this session rebases the stack.

The release gate now includes the multi-host job. It will fail on cloned-host-9p until strif-urp7 is fixed. To check a fix: sudo python3 devtools/netfs/multihost_lab.py run cloned-host-9p

Status 2026-12-23: full run through the new driver in progress.
