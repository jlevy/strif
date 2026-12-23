---
type: is
id: is-01mahn8s7h4ese1e6ynns5wrzv
title: "[bug] NFSv4.2: post-kill acquire timed out after 13 s with no holder left ('contended by another process'); seen once in CI"
kind: bug
status: open
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
created_at: 2026-12-23T14:35:46.801Z
updated_at: 2026-12-23T14:43:06.984Z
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

CORRECTION 2026-12-23: not random. It failed 2 of 2 runs with the new setup script (jobs 158667722659 and 158673377876, 13.2 s both times) and in 0 of the 10 earlier runs checked with the old inline setup. Something in the setup in devtools/netfs/loopback.sh triggers it. Whether the cause is the script, the harness or strif is not known yet. Being investigated by this session; no action needed from others yet.
