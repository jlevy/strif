---
type: is
id: is-01mahn8s7h4ese1e6ynns5wrzv
title: "[bug] NFSv4.2: post-kill acquire timed out after 13 s with no holder left ('contended by another process'); seen once in CI"
kind: bug
status: open
priority: 1
version: 3
labels: []
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
created_at: 2026-12-23T14:35:46.801Z
updated_at: 2026-12-23T14:58:46.877Z
---
Seen once in CI on real loopback NFSv4.2 with two client caches: run 51357197054, job 158667722659, PR 25 head 90dcaea (src identical to bc282ac).

sigkill-stress: FAIL holds=545 kills=50 overlaps=0 recovery_ms=13196.4
LockTimeoutError: could not acquire lock ... within 10s (contended by another process)

All workers were dead or joined before the recovery attempt, so nothing else was using the lock. Mutual exclusion held.

In the ten earlier runs checked, every recovery on NFS took 4 to 24 ms, so this is intermittent. PR 25 moved the mount setup into a script, but the mounts, options and harness arguments are the same.

What the code shows: "contended by another process" is used only when the last inspection has no token, i.e. lock absent or empty, or no inspection at all (restage loop).
Hypothesis, NOT confirmed: a stale client cache makes <lock> or .locktmp look absent or empty while the server still has it, so rename or mkdir keeps failing. The 3.2 s overrun past the 10 s timeout matches acregmin/acdirmin-scale caching or one slow RPC.

Next: this session is trying to reproduce it in the VM lab and will add results here.

## Notes

Status 2026-12-23 (replaces the earlier notes here).

Failed in 2 of 4 CI runs on PR 25 (jobs 158667722659 and 158673377876), and in 0 of the 11 earlier runs checked on PR 24. The lock source is the same in all four and bc282ac. The PR 25 setup script then passed twice unchanged, so the failure is intermittent. Whether the new setup makes it more likely is not known. Cloud provider is ruled out: both AWS and Azure runners have passed.

Evidence from the two failures:
- Recovery failed after 13.196 s and 13.234 s against a 10 s timeout.
- In the first, the kill phase overran by about 30 s, which equals three workers hitting the 10 s join limit. Three of the six workers use each mount, so probably one mount stayed stuck for over 40 s while the other worked. This is inferred from timing, not observed.
- 0 overlaps in both.

Not reproduced in VMs so far: 36 kill bursts on kernel 6.8, 63 on 7.0.

PR 25 now prints the slowest, first and last filesystem calls plus each mount's view when recovery fails, so the next occurrence should show the cause.
