---
type: is
id: is-01maj5hwfe2xxar42gtd6wtcmt
title: "mkdir_lock on Linux SMB: SIGKILL can leak a server handle and leave the free lock unavailable (.__smb* placeholder)"
kind: bug
status: in_progress
priority: 2
version: 5
delegate: claude-code@vm
labels: []
dependencies: []
hold: null
hold_until: null
created_at: 2026-12-23T19:20:22.254Z
updated_at: 2026-12-23T22:23:00.172Z
started_at: 2026-12-23T19:28:15.423Z
---
CI SMB job at da60c44 (lock code c822e72): after the kill test, <lock>/ held only .__smb0016 and every acquire timed out. Kernel log: 'Close cancelled mid failed rc:-9'. Likely cause: the killed process's open handle was never closed on the server, so the delete stays pending until the SMB session ends. VM test with a handle held open: unlink and rename of the placeholder give ENOENT, rmdir ENOTEMPTY; renaming <lock> works only from another SMB session and is unsafe (it could move a successor's live lock). So no safe protocol fix is known. No overlap. Documented under Operational Boundaries on PR #25. Possible improvement: name this state in LockTimeoutError.

## Notes

Maintainer guidance 2026-12-23: no users yet, so the format may change; but weigh over-engineering and prefer the smallest sound fix.

Cause: the Linux SMB client leaks a server handle when a process is killed during open() (smb2_handle_cancelled_mid reads the tree id from an async reply). A leaked handle alone does not block a lock: old and new code both recover after about 35 s. A leaked handle plus live waiters does: their reads refuse the release rename three times, release unlinks in place, and the delete stays pending. Reproduced on demand: old code blocked 2 of 3 runs, new code 0 of 3.

Fix (no format change): on Linux SMB, release retries the rename for up to 45 s and never unlinks in place on EIO; a waiter reads each record at most once, after 2 s or at its deadline. Committed locally as 44a2ce1, NOT pushed: independent review and random-kill tests are running. It touches inspection and release in src/strif/mkdir_locking.py, so please check here before editing those parts.
