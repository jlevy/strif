---
type: is
id: is-01ma7y2xf7n9dfwnzxgdngyj7d
title: "dir_lock: add a machine-unique component to the Windows boot identifier"
kind: feature
status: closed
priority: 4
version: 2
labels:
  - mkdir-lock-followup
dependencies: []
created_at: 2026-12-19T19:57:27.399Z
updated_at: 2026-12-19T22:47:26.756Z
closed_at: 2026-12-19T22:47:26.755Z
close_reason: "Settled by the required owner.machine_id (keyed HMAC-SHA256 of Windows MachineGuid / machine-id / macOS hardware UUID) from PR #17 L1 (9714026, 8bf7fea, 9d196a0). Windows no longer compares the inexact boot:<seconds> estimate: a non-null, equal machine_id scopes the (pid, create_time) probe, so clock steps no longer split a boot and same-named machines with different machine ids no longer match. Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7876100837"
resolution: null
duplicate_of: null
---
Optional hardening from PR #17 Review K finding K11. The Windows liveness scope is the host name plus boot:<epoch seconds> (±5 s), so same-named hosts booted together, or process-isolated containers sharing a --hostname on one node, could match. Round 7 documented that reclaim assumes unique host names and recommends reclaim_dead=False for cloned-VM fleets. Hardening: include MachineGuid (HKLM\SOFTWARE\Microsoft\Cryptography, via winreg) in boot_id; this is a wire-visible change, so decide before or with a minor format version. Settle the risk first with two same-named process-isolated containers on one node sharing a volume.
