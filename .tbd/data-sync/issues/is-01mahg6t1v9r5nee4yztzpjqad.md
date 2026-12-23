---
type: is
id: is-01mahg6t1v9r5nee4yztzpjqad
title: "[SMB] release() can raise NotADirectoryError on a transient non-directory reading"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: antigravity-72e84a5c@spud10.local
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T13:07:19.227Z
updated_at: 2026-12-23T13:20:01.932Z
started_at: 2026-12-23T13:20:01.930Z
---
PR #24 b3656e3 added _confirm_not_a_dir_on_smb to the acquire paths only. _check_release_inspection still trusts the first not_a_dir from _inspect_lock_path. Simulated only (os.lstat patched to return a regular file's stat once for <lock>, _is_linux_smb_filesystem forced True): MkdirLock.release() raises 'refusing to release lock path ...: lock path is not a directory' and the lock stays held. Not observed on a live mount. The same transient was observed live on acquire in run 51337610822 (06f24ee). Suggested fix: apply the same bounded recheck before raising in the release path.
