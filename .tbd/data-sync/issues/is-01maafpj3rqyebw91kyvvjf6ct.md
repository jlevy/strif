---
type: is
id: is-01maafpj3rqyebw91kyvvjf6ct
title: "Independently review PR #17 for locking correctness, design scope, and squash readiness"
kind: task
status: closed
priority: 1
version: 4
delegate: codex@192.168.2.128
labels: []
dependencies: []
hold: null
hold_until: null
review: null
created_at: 2026-12-20T19:43:45.784Z
updated_at: 2026-12-20T20:01:02.838Z
started_at: 2026-12-20T19:44:04.745Z
closed_at: 2026-12-20T20:01:02.838Z
close_reason: Completed the independent report-only review of 1e8555e. Findings P1–P9 and verification are in the notes. Hold the PR and rc1 until the exclusion and recovery findings are addressed.
resolution: null
duplicate_of: null
---
Read-only engineering assessment at 1e8555e against eadc612. Check intended guarantees, alternative primitives, operational assumptions, test evidence, and merge shape. No code, PR, release or merge changes.

## Notes

Senior design review P, round 12, report only. PR #17 at 1e8555e365b7ab6d8020053a06229a0e16dad9ad against master eadc612621f555fed99aad9094993e281e5d9cdb. All eight changed files covered. Three independent reviewers covered the filesystem state transitions, process identity, and public API. Review complete. Hold merge and rc1.

P1 (Blocker) In src/strif/mkdir_locking.py lines 1151, 3676 and 3690 a PID number authorizes inherited handles. When a PID 1 process forks into a fresh PID namespace the child can also be PID 1. Real forks with just that PID observation simulated admitted a second writer on direct, normal and exceptional exits, even with reclaim_dead=False. Bind handles to a process generation rotated in the existing child hook. Test nested namespaces on Linux.
P2 (Blocker for shared mounts) Lines 1295–1312 and 3500–3581 require fresh pathname bindings. Two real operator processes and real renames, injecting only four cached open and lstat lookups, admitted two successors. After A moves T and scans no B guard, B publishes and validates the old T at its cached name. A deletes the tombstone, S enters, B moves S, U enters. See also review I's residual assumption. No live NFS or SMB mount tested. Exercise independent clients, not only loopback, before claiming shared support (strif-3gkl).
P3 (Blocker for Windows aliases) Lines 1196–1220, 1278–1279 and 3518. Modeling Win32 normalization of state.lock and state.lock. yields one lock with two different administration directories and admits two holders. Reject ambiguous spellings and require aliases to share one administration directory before mutation, or retire only the token-specific file. Verify on NTFS including enabled short names.
P4 (High) Lines 3090–3096 disarm recovery before returning. A trace interruption at return, or interruption during pruning plus one release EIO, strands a running process's lock without a handle or recovery note. Keep the single bounded reconciliation path armed until return.
P5 (High) docs/mkdir-lock-reference.md lines 488–494 recommend Forbid plus podReplacementPolicy Failed as sufficient for a common instance ID. The upstream Kubernetes CronJob controller explicitly permits overlap. Remove this example as a guarantee and make takeover require an independent exclusion guarantee.
P6 (Medium) Lines 2294–2305 swallow EIO opening the stage directory and still publish without its required flush. Propagate actual I/O failures.
P7 (Medium) Lines 3519–3530 treat evidence of a generation's retirement as evidence that this caller retired it. Two real operators both returned True with only one successful rename. Use per-attempt evidence or define idempotent success.
P8 (Medium) Lines 3687–3693 report loss after a successful signal-handler release of the same handle. Synchronize publication of released state and check it on a false result.
P9 (Low) Lines 155–180 in tests/test_mkdir_locking.py constrain implementation details. Retain behavioral and dependency coverage while removing source-word bans. Clarify contention deadlines versus blocked system calls in README.md lines 525–534.

Before freezing v1, compare a sole token-named owner file staged under the lock directory. Retire only that file into a unique receipt outside the directory, then remove only an empty directory. A small model checked 180 orders each with empty-destination replacement allowed and denied, plus one live POSIX replay. Recheck crash windows, ambiguous replies, platform sharing errors and permissions before adoption. Coordinate changes with metaproc #141 and tbd #387. Preserve the current API, staged publication and no age expiry.
Evidence includes 11 green checks at run 50670078934, local make check 418 passed and 8 skipped on macOS Python 3.14.7, and eight workers with 320/320 updates after a holder crash. The repository allows squash and PR #17 is standalone. Replace the default 31-commit message with a rationale and limitations after fixes. No code or pull request changed.
