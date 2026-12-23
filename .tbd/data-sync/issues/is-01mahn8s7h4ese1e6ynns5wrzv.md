---
type: is
id: is-01mahn8s7h4ese1e6ynns5wrzv
title: "[bug] NFSv4.2 on Linux 7.0: acquire stalls on a stale .locktmp entry (directory delegations) and times out on a free lock"
kind: bug
status: closed
priority: 1
version: 9
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T14:35:46.801Z
updated_at: 2026-12-23T17:38:42.771Z
started_at: 2026-12-23T15:24:17.917Z
closed_at: 2026-12-23T17:38:42.771Z
close_reason: "Done and passing in CI on PR #25: hung workers fail, recovery through every mount, SMB broken-lock probe, mount options recorded; vfat/exfat/btrfs/xfs/tmpfs/overlayfs job (loopback.sh disks); NFSv4.1 loopback and two-host contention-nfs41 pass; stale-cache fuzz ~39,700 steps in CI with no stall."
resolution: null
duplicate_of: null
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

PARTLY FIXED in 5f7b859 on feat/mkdir-lock-v1. CI still failed once on that commit (PR 24, first kill round), while 7 of 7 rounds passed on PR 25 with the same lock code. A second stuck state remains; this session is on it.

Cause: on Linux 7.0, NFSv4 directory delegations let one mount keep a cached .locktmp after another mount of the same export on the same host replaced it. mkdir gave EEXIST, lstat succeeded, and every use gave ENOENT.

Also affected release(): it raised OSError and left the lock held. Found while reproducing; not seen in CI.

Fix: after such a failure, set the timestamp of .locktmp (and of <lock> during release). Of 14 operations tried, only this cleared the stale entry; listdir, fsync, forced statx and rmdir did not.

Verified: deterministic reproduction on kernel 7.0 fails on 5ee7042 and passes with the fix (multihost_lab.py run stale-directory, PR 25). Two regression tests fail without the fix. Lock behavior between two separate hosts recovered even on the old code (one acquire and one release tried).
