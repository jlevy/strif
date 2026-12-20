---
type: is
id: is-01maaknt07w4ng9crpzera3maz
title: Implement token-named owner-file retirement protocol (owner-<token>.json + retire-<attempt_id>.json) with all 9 adversarial guards
kind: task
status: in_progress
priority: 1
version: 4
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01maagq15hw1mqtemb1br9qsd2
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
created_at: 2026-12-20T20:53:15.397Z
updated_at: 2026-12-20T22:15:00.802Z
started_at: 2026-12-20T20:53:19.065Z
---
Layer 3 (refactor/mkdir-lock-v1-impl): Replace lock_info.json + stale-<token>/ + guard-<id> + guard-owner liveness with <lock>/owner-<token>.json retired via rename(L/owner-<token>.json, .<lock>.locktmp/retire-<attempt_id>.json) -> os.rmdir(L) -> unlink(retire-<attempt_id>.json). Structurally dissolves Astra P2 (NFS acdirmin stale-lookup ABA), P3 mutual-exclusion alias break, and P7 (concurrent-operator double-True), deleting ~590 LOC of guard/tombstone machinery. Implements all 9 adversarial guards: (1) retire ENOENT/ESTALE/EINVAL checks retire-<attempt_id>.json first, then re-inspects L fresh and recreates .locktmp/ up to _LOCKTMP_RACE_RETRIES if owner-<token>.json is still present; (2) keep detach-first clean-<id>/ strictly for third-party pruning of expired stage-<token>/ dirs; (3) create owner-<token>.json mode 0o664, touch mtime best-effort before retire, prune retire-*.json using max(st_mtime, st_ctime) on POSIX with >=300s retention; (4) reconcile lost NFSv3 retire replies on ENOENT, ESTALE, and macOS EINVAL; (5) platform-agnostic kind=='empty' -> os.rmdir(L) -> retry rename with 1 post-deadline retry for timeout=0 + Windows STATUS_DELETE_PENDING PermissionError retry in inspect/contention; (6) handle owner-<T>.json vanishing between listdir and open as empty/absent (never invalid) and enforce record['token']==filename_token; (7) MkdirLock.release() on same-inode empty L returns False (LockLostError), not OSError; (8) close lock_fd before rmdir(L) and locktmp_fd before _try_remove_empty_locktmp(); (9) check sticky parent S_ISVTX before dead-owner reclaim retires another UID's owner-<T>.json.

## Notes

Delivered on Stack #23 Layer 3 PR #22 (branch refactor/mkdir-lock-v1-impl @ 599afcc4, 11/11 CI green in run 50686734632, independently Approved with 0 findings remaining). Ready for Astra/human review; close on merge.
