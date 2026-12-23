---
type: is
id: is-01mahmq3q8ryr832v9aeaqa3ac
title: "9p: acquire_mkdir_lock raises spurious FileNotFoundError under cross-host contention with SIGKILLs"
kind: bug
status: closed
priority: 2
version: 5
delegate: antigravity-72e84a5c@spud10.local
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
review: null
review_changed_at: 2026-12-23T19:27:27.608Z
created_at: 2026-12-23T14:26:07.720Z
updated_at: 2026-12-23T19:27:27.608Z
started_at: 2026-12-23T15:12:36.102Z
closed_at: 2026-12-23T19:27:27.608Z
close_reason: "Fixed in 5ee7042 (PR #24) and live-verified by claude-code@vm in 13/13 multi-host QEMU VM scenarios at c822e72 (including cloned-host-9p and 9p contention with SIGKILLs; PR #25 1c3523c CI green)."
resolution: null
duplicate_of: null
---
Seen once at bc282ac in 45 s of contention from two VMs (2 processes each, SIGKILL about every 4 s) on a virtio-9p share: FileNotFoundError on rename(.nine.lock.locktmp/stage-<token>, nine.lock). 142 holds completed with 0 exclusion violations. _try_commit_stage re-raises ENOENT when stage_dir.exists() is still true, so this is likely a transient ENOENT on the destination or a stale dentry. It fails loudly and safely. Not seen on NFSv4.2 or NFSv3.

## Notes

Fixed in 5ee7042 on feat/mkdir-lock-v1 (PR #24): _try_commit_stage() now revalidates parent and .locktmp, checks _reconcile_lost_rename() before stage_dir.exists(), and retries bounded transient ENOENT up to 3 times while failing fast on missing parent directories. Verified by test_commit_rename_transient_enoent_revalidates_and_retries and 13/13 green CI (runs 51367820690, 51367820602). Ready for live 9p contention verification.
