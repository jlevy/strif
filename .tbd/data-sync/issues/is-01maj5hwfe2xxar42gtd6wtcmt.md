---
type: is
id: is-01maj5hwfe2xxar42gtd6wtcmt
title: "mkdir_lock on Linux SMB: SIGKILL can leak a server handle and leave the free lock unavailable (.__smb* placeholder)"
kind: bug
status: in_progress
priority: 2
version: 4
delegate: claude-code@vm
labels: []
dependencies: []
hold: null
hold_until: null
created_at: 2026-12-23T19:20:22.254Z
updated_at: 2026-12-23T20:51:48.471Z
started_at: 2026-12-23T19:28:15.423Z
---
CI SMB job at da60c44 (lock code c822e72): after the kill test, <lock>/ held only .__smb0016 and every acquire timed out. Kernel log: 'Close cancelled mid failed rc:-9'. Likely cause: the killed process's open handle was never closed on the server, so the delete stays pending until the SMB session ends. VM test with a handle held open: unlink and rename of the placeholder give ENOENT, rmdir ENOTEMPTY; renaming <lock> works only from another SMB session and is unsafe (it could move a successor's live lock). So no safe protocol fix is known. No overlap. Documented under Operational Boundaries on PR #25. Possible improvement: name this state in LockTimeoutError.

## Notes

Fable deep dive running on a proper fix (worktree strif-smb at c822e72). Constraint update from the maintainer on 2026-12-23: zero users and no downstream dependencies, so the on-disk format may change. A result may touch inspection, release and the layout in src/strif/mkdir_locking.py: please check here before large edits to those parts.
Maintainer guidance 2026-12-23: weigh over-engineering. Compare doing nothing beyond docs and a clearer error, the smallest mitigation, and a complete fix. If only a complex fix is found, look for an alternative or get a fresh, deeper investigation before building it.
