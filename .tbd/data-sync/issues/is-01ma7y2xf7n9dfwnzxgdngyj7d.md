---
type: is
id: is-01ma7y2xf7n9dfwnzxgdngyj7d
title: "dir_lock: add a machine-unique component to the Windows boot identifier"
kind: feature
status: open
priority: 4
version: 1
labels:
  - mkdir-lock-followup
dependencies: []
created_at: 2026-12-19T19:57:27.399Z
updated_at: 2026-12-19T19:57:27.399Z
---
Optional hardening from PR #17 Review K finding K11. The Windows liveness scope is the host name plus boot:<epoch seconds> (±5 s), so same-named hosts booted together, or process-isolated containers sharing a --hostname on one node, could match. Round 7 documented that reclaim assumes unique host names and recommends reclaim_dead=False for cloned-VM fleets. Hardening: include MachineGuid (HKLM\SOFTWARE\Microsoft\Cryptography, via winreg) in boot_id; this is a wire-visible change, so decide before or with a minor format version. Settle the risk first with two same-named process-isolated containers on one node sharing a volume.
