---
type: is
id: is-01mahkmp556pz8jx020vqaj3nk
title: "NFS QA runbook and multi-host lock testing: QEMU NFS server + two client VMs, plus cross-host witness"
kind: task
status: closed
priority: 1
version: 6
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
updated_at: 2026-12-23T19:26:29.953Z
started_at: 2026-12-23T14:14:34.189Z
closed_at: 2026-12-23T19:26:29.948Z
close_reason: "Delivered in PR #25 (1c3523c, CI green): standalone loopback nfs/smb/disks, stale-cache fuzzer, multi-host lab (13/13 at c822e72), witness, runbook, release gate."
resolution: null
duplicate_of: null
---
User-requested: manual NFS testing in parallel with the correctness review, and a repeatable QA runbook for extensive NFS behaviour testing, also usable on a real network drive.

## Notes

Owner: Claude Code Cloud session (user request, 2026-12-23).

Setup: QEMU VMs with Ubuntu kernel 6.8: one kernel NFS server and two clients, each with its own kernel, clock, machine ID and boot ID. A TCP witness orders events instead of comparing clocks.

Results at bc282ac unless noted. All timings are CPU-emulated and not meaningful.
- PASS live and dead remote holder on NFSv4.2 (at 89dee6e).
- PASS contention from both hosts: v4.2 97 holds without kills and 54 with 33 kills; v3 61 holds with kills; 9p 142 holds with 21 kills. 0 violations. The witness flags a deliberately broken lock.
- PASS client power loss and reboot, server restart, 22 s partition with a 10 s lease (NFSv4.2).
- PASS cloned host with a different boot ID on NFSv4.2: fails closed.
- FAIL the same on 9p: takes a live lock. strif-urp7.
- FAIL snapshot clones with the same boot ID on NFSv4.2: takes a live lock. Documented limit. strif-s8au.
- 9p contention raised one spurious FileNotFoundError. strif-zc3f.

An earlier contention run (6 and 11 holds) was too weak to count and was replaced.
