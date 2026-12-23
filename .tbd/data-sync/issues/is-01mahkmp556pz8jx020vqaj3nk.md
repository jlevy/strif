---
type: is
id: is-01mahkmp556pz8jx020vqaj3nk
title: "NFS QA runbook and multi-host lock testing: QEMU NFS server + two client VMs, plus cross-host witness"
kind: task
status: in_progress
priority: 1
version: 4
delegate: claude-code@vm
labels:
  - network-fs
  - mkdir-lock-followup
dependencies:
  - type: blocks
    target: is-01mahm1yyg6f4er5g3938t2kwb
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T14:07:19.716Z
updated_at: 2026-12-23T14:14:34.704Z
started_at: 2026-12-23T14:14:34.189Z
---
User-requested: manual NFS testing in parallel with the correctness review, and a repeatable QA runbook for extensive NFS behaviour testing, also usable on a real network drive.

## Notes

Owner: Claude Code Cloud session (user request, 2026-12-23).

Setup: three QEMU VMs (no KVM, so CPU-emulated), Ubuntu kernel 6.8.0-163, each with its own kernel, hostname, machine ID and boot ID: one kernel nfsd server and two NFS clients. A TCP witness replaces CLOCK_MONOTONIC, which cannot be compared between hosts.

Results so far, code at 89dee6e, NFSv4.2 default options:
- PASS live holder on c1 blocks c2; c2 acquires after release.
- PASS c2 does not reclaim c1's SIGKILLed holder (holder_state unknown); c1 reclaims it.

Next: contention with SIGKILL on both hosts (v4.2 and v3), client power loss and reboot, cloned machine IDs, server restart, network partition, 9p. Then rerun on bc282ac or the newest head.
