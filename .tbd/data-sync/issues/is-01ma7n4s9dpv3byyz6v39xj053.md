---
type: is
id: is-01ma7n4s9dpv3byyz6v39xj053
title: "tbd: evaluate porting lockfile.ts to mkdir_lock/v1.0 behind a repo-format gate (file in the tbd tracker; not part of #387)"
kind: task
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma7khq0tdbjxzvc5r39pn4vm
created_at: 2026-12-19T17:21:11.468Z
updated_at: 2026-12-19T17:21:11.468Z
---
Recommendation for the tbd tracker (not part of docs PR #387; needs the user's go-ahead before filing there).

`packages/tbd/src/utils/lockfile.ts` (897 lines, 43 tests in 4 files, 6 direct `withLockfile` call sites in 5 modules, 19 `withSharedDataSyncLock` callers) is a different on-disk protocol from `mkdir_lock/v1.0`: `mkdir(<lock>)` election (`:653`) then `rename(<lock>.owner-<uuid>, <lock>/owner)` (`:661`); record `<lock>/owner/record` = `{version: 1, token, host, pid}`; sibling sidecars `.owner-*` / `.stale-*` / `.released-*`; 30-minute age gate (`staleMs`, `:105`) plus `utimes` heartbeat for the data-sync lock.

The two must never share a lock path. Executed on Linux 6.18 ext4 with strif 43fa7b4: an empty directory at the lock path (the state between `:653` and `:661`) is overwritten by `acquire_mkdir_lock(timeout=0)`, giving two holders; an installed `owner/record` generation makes v1.0 fail closed with `LockTimeoutError`.

`mkdir_lock/v1.0` specifies what the four open tbd lock beads each ask for separately: `tbd-s20n` (boot id, PID namespace, start time in the owner record), `tbd-iiys` (immediate proven-dead reclaim with no 30-minute gate), `tbd-7gvg` (hazard-guarded tombstone pruning), `tbd-7253` (no-follow checks, holder metadata in the timeout error, one tombstone target). Evaluate a TypeScript port of v1.0 as the single way to close them.

Constraint: old and new tbd versions run side by side on one checkout (this session's `tbd` wrapper pins `get-tbd@0.11.0` against a v0.14.0 repo), and `withSharedDataSyncLock` is itself the lock that format migration relies on (`docs/tbd-format-versioning.md:346`, "Hold the shared lock for the duration"). A port therefore needs new lock path names and a repository-format bump that older clients refuse, planned as a spec, not a patch.

Also fix `lockfile.ts:11-15`, which says Git uses "the same strategy"; Git uses `O_CREAT | O_EXCL` regular files with no automatic stale recovery.
