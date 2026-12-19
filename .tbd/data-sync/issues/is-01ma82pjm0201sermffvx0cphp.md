---
type: is
id: is-01ma82pjm0201sermffvx0cphp
title: "PR #17 I7: Windows boot id is the difference of two clocks; a clock correction splits one boot"
kind: bug
status: open
priority: 3
version: 2
labels:
  - mkdir-lock-followup
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T21:18:05.951Z
updated_at: 2026-12-19T21:18:33.451Z
---
Review I (correctness, round 7) finding I7: https://github.com/jlevy/strif/pull/17#pullrequestreview-6426241186

## Notes

Deferred from PR #17 round 7 (Review I, I7). Needs a Windows host to measure. boot:<epoch> = int(time.time() - GetTickCount64()/1000) moves with clock corrections, so two processes on either side of a correction above 5 s disagree and a crashed holder's own replacement cannot reclaim it (fails closed: wedged, not stolen). With strif-2a5y, boot:<seconds> ids also never qualify for the earlier-boot rule, so a Windows reboot always needs an operator. Options: (1) on Windows drop the boot gate and rely on (pid, creation FILETIME), deciding together with strif-mmw8 (MachineGuid host identity, K11), since the epoch doubles as a weak machine identity; (2) keep the gate but read boot time from a single kernel source. To settle: print _local_boot_id(), step the clock by 10 s, compare with a fresh process.
