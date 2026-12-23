---
type: is
id: is-01mahg6t1v9r5nee4yztzpjqad
title: "[SMB] release() can raise NotADirectoryError on a transient non-directory reading"
kind: bug
status: closed
priority: 2
version: 3
delegate: antigravity-72e84a5c@spud10.local
labels:
  - network-fs
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
review: null
created_at: 2026-12-23T13:07:19.227Z
updated_at: 2026-12-23T13:45:28.900Z
started_at: 2026-12-23T13:20:01.930Z
closed_at: 2026-12-23T13:45:28.900Z
close_reason: "Fixed in 8937cfd and bc282ac: unified Linux SMB non-dir lstat revalidation across acquire/release, retried syscall ENOTDIR during retirement, fixed pre-unlink EIO handling, and kept _linux_statfs_magic stateless. Confirmed by test_linux_smb_release_rechecks_transient_non_directory_lstat and 13/13 green CI (runs 51346716910, 51346716926)."
resolution: null
duplicate_of: null
---
PR #24 b3656e3 added _confirm_not_a_dir_on_smb to the acquire paths only. _check_release_inspection still trusts the first not_a_dir from _inspect_lock_path. Simulated only (os.lstat patched to return a regular file's stat once for <lock>, _is_linux_smb_filesystem forced True): MkdirLock.release() raises 'refusing to release lock path ...: lock path is not a directory' and the lock stays held. Not observed on a live mount. The same transient was observed live on acquire in run 51337610822 (06f24ee). Suggested fix: apply the same bounded recheck before raising in the release path.
