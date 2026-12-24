---
type: is
id: is-01maj5hwfe2xxar42gtd6wtcmt
title: "mkdir_lock on Linux SMB: SIGKILL can leak a server handle and leave the free lock unavailable (.__smb* placeholder)"
kind: bug
status: in_progress
priority: 2
version: 7
delegate: claude-code@vm
labels: []
dependencies: []
hold: null
hold_until: null
created_at: 2026-12-23T19:20:22.254Z
updated_at: 2026-12-24T00:04:52.282Z
started_at: 2026-12-23T19:28:15.423Z
---
CI SMB job at da60c44 (lock code c822e72): after the kill test, <lock>/ held only .__smb0016 and every acquire timed out. Kernel log: 'Close cancelled mid failed rc:-9'. Likely cause: the killed process's open handle was never closed on the server, so the delete stays pending until the SMB session ends. VM test with a handle held open: unlink and rename of the placeholder give ENOENT, rmdir ENOTEMPTY; renaming <lock> works only from another SMB session and is unsafe (it could move a successor's live lock). So no safe protocol fix is known. No overlap. Documented under Operational Boundaries on PR #25. Possible improvement: name this state in LockTimeoutError.

## Notes

Fixed on PR 24 (2717f21, 4af59ae); standalone reproduction on PR 25 (1be5847, devtools/netfs/smb_client_bugs.py). Reviewed. Closing once CI is green on both. The inspection and release code in mkdir_locking.py is free to edit again; strif-ictz is next there (I am taking it).
