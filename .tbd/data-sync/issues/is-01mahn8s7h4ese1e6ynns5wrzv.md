---
type: is
id: is-01mahn8s7h4ese1e6ynns5wrzv
title: "[bug] NFSv4.2 on Linux 7.0: acquire stalls on a stale .locktmp entry (directory delegations) and times out on a free lock"
kind: bug
status: in_progress
priority: 1
version: 6
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T14:35:46.801Z
updated_at: 2026-12-23T15:24:17.917Z
started_at: 2026-12-23T15:24:17.917Z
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

CAUSE FOUND 2026-12-23 (replaces the earlier notes here). CI job 158686905348 on PR 25 (head 9d5ad68, src same as bc282ac) failed with diagnostics on. Runner kernel: 7.0.0-1020-azure, which has NFSv4 directory delegations.

What the stuck mount did, over and over for 13 s (1,033 calls, none slow):
1. os.mkdir(.locktmp) -> EEXIST (it exists on the server)
2. os.lstat(.locktmp) -> ok, but this is a stale cached copy of an older, deleted .locktmp
3. os.mkdir(.locktmp/stage-...) -> ENOENT
4. os.listdir(parent) -> ok. This is _revalidate_parent_dir, and it does not clear the stale entry.
At the end, that mount showed lock=ESTALE and an old .locktmp listing, while the second mount showed the lock absent. Three workers were also stuck for over 10 s. No overlap: this is a liveness bug, not an exclusion bug.

Why refresh fails (inferred): the server lists a read delegation on the parent and on .locktmp for the client, so the client trusts its cache. All four test mounts share one NFS client identity, and a server need not recall a delegation when the change comes from the same client.

CONFIRMED: with nfsv4 directory_delegations=N on the same runner kernel, 26 of 26 NFSv4.2 kill rounds passed (job 158693855907). With it on, 3 of 9 failed.

Affected: one host with two separate mounts of the same export (nosharecache; possibly containers with their own mounts).
Separate hosts: not reproduced. 3 of 3 contention runs between two VMs on kernel 7.0 passed, including workers killed during a hold. Those VMs are slow, about 65 holds per run, so this is weak evidence.

Reproduce: devtools/netfs/loopback.sh nfs on Linux 7.0 (PR 25). KILL_ROUNDS=25 for more rounds.
The NFS check on PR 25 and the release gate will usually fail until this is fixed or the setup is ruled out of scope.

Not a fix, but worth knowing: rmdir(.locktmp) was tried once at the end and got ENOTEMPTY, so the ESTALE workaround in _ensure_locktmp_dir would not have cleared this.
