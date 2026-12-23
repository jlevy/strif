---
type: is
id: is-01maj5hwfe2xxar42gtd6wtcmt
title: "mkdir_lock on Linux SMB: SIGKILL can leak a server handle and leave the free lock unavailable (.__smb* placeholder)"
kind: bug
status: in_progress
priority: 2
version: 6
delegate: claude-code@vm
labels: []
dependencies: []
hold: null
hold_until: null
created_at: 2026-12-23T19:20:22.254Z
updated_at: 2026-12-23T23:35:42.902Z
started_at: 2026-12-23T19:28:15.423Z
---
CI SMB job at da60c44 (lock code c822e72): after the kill test, <lock>/ held only .__smb0016 and every acquire timed out. Kernel log: 'Close cancelled mid failed rc:-9'. Likely cause: the killed process's open handle was never closed on the server, so the delete stays pending until the SMB session ends. VM test with a handle held open: unlink and rename of the placeholder give ENOENT, rmdir ENOTEMPTY; renaming <lock> works only from another SMB session and is unsafe (it could move a successor's live lock). So no safe protocol fix is known. No overlap. Documented under Operational Boundaries on PR #25. Possible improvement: name this state in LockTimeoutError.

## Notes

Two Linux SMB client bugs, two small fixes, no format change. Committed locally as 2717f21 and 43a1d13, NOT pushed yet: final review and SMB runs in progress. They touch staging, inspection and release in src/strif/mkdir_locking.py, so please check here before editing those parts.
(1) Leaked server handle after a kill during open(), plus live waiters: old code blocked the lock for good in 3 of 7 runs; the fix in 0 of 15 so far. Release now retries the rename for up to 60 s and never unlinks in place on EIO; each process reads a record once.
(2) Phantom .locktmp: the client keeps a deleted directory forever (delete-pending flag, never revalidated), so mkdir says EEXIST and use says ENOENT. Reproduced on demand 4 times: old code failed 4 of 4, the fix passed 4 of 4. Fix: rename a new empty directory onto it.
