---
type: is
id: is-01mah31qyj3t3qfzh22xnzg3wm
title: "Review Q (Layer 3): drop (dev, ino) release binding (Q7/Q10), collapse dual POSIX/Win helpers (Q8), and make lock_name informational (Q11)"
kind: task
status: closed
priority: 1
version: 4
delegate: antigravity-72e84a5c@spud10.local
labels: []
dependencies:
  - type: blocks
    target: is-01mah31r8j58qn14v0h5gf0e7v
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
review: null
created_at: 2026-12-23T09:17:21.745Z
updated_at: 2026-12-23T11:24:58.928Z
started_at: 2026-12-23T10:01:22.311Z
closed_at: 2026-12-23T11:24:58.928Z
close_reason: "Delivered on Layer 3 (PR #22 @ 82a0b8b, -745 net LOC, 11/11 CI green, independently approved) and included in standalone PR #24 (0328832)."
resolution: null
duplicate_of: null
---
Layer 3 (refactor/mkdir-lock-v1-impl, PR #22): Major simplification preserving every safety guarantee: (Q7) remove (st_dev, st_ino) binding from MkdirLock.release() (token-named retirement is safe by construction; fixes false LockLostError on automount/NFS remounts & FAT/exFAT/SMB noserverino inode reloads); (Q10) make _dev, _ino, _pid private on MkdirLock (public API: lock_path, token, released); (Q8) collapse duplicated POSIX-pinned (dir_fd) vs Windows-path helpers into one clean path-based implementation using lstat + O_NOFOLLOW|O_NONBLOCK on POSIX and Win32 CreateFileW(FILE_SHARE_DELETE | FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS) inside one _read_regular_file() helper (~500-700 LOC reduction); (Q11) make lock_name informational/optional on read (keep writing it, never brick a moved lock directory as invalid).
