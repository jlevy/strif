---
type: is
id: is-01m9tsvws0w0nt7nq3tkxwknvt
title: Implement src/strif/file_lock.py (dir_lock, acquire_dir_lock, DirLock, LockTimeoutError, local_file_lock)
kind: task
status: closed
priority: 1
version: 4
delegate: antigravity-ace24e89@macbookpro
labels: []
dependencies:
  - type: blocks
    target: is-01m9tsvyg9s8bz8x24cncktmnd
parent_id: is-01m9tsvqkv0799kgfn357jrk6r
hold: null
hold_until: null
review: null
created_at: 2026-12-14T17:33:35.380Z
updated_at: 2026-12-15T00:33:01.719Z
started_at: 2026-12-15T00:07:22.558Z
closed_at: 2026-12-15T00:33:01.719Z
close_reason: Implemented, verified locally across Python 3.10-3.14, and CI green on https://github.com/jlevy/strif/pull/17 (HEAD fb41efd9dc5379cd0bac7458d1c, run https://github.com/jlevy/strif/actions/runs/49429948175).
resolution: null
duplicate_of: null
---
Add src/strif/file_lock.py, re-export in src/strif/__init__.py, and document in README.md matching strif style and Python 3.10-3.14 typing. Two explicit primitives per https://github.com/jlevy/tbd/pull/387: (1) local_file_lock(path, *, timeout=...) using fcntl.flock on POSIX and ctypes LockFileEx on Windows for verified single-host local regular files (never fcntl.lockf, never directory fds); (2) dir_lock / acquire_dir_lock / DirLock / LockTimeoutError for shared POSIX mounts (macOS, Linux, Windows, SMB, NFSv3/v4) using 1-syscall os.rename(populated_stage_dir, lock_path) with exclusive <lock>/owner.json (no empty-dir window, no recursive tree walkers), reclaim_dead=False default fail-closed + optional reclaim_dead=True proven-dead local only (no timed stale_after/is_stale), single-syscall non-empty dead quarantine os.rename(lock_path, .<name>.stale-<token>), O_DIRECTORY|O_NOFOLLOW dir_fd inspection (EACCES/ELOOP fail-closed), bounded Windows PermissionError retry, lost NFS RENAME recovery, age-bounded sidecar pruning, and rich LockTimeoutError diagnostics. Reference: https://github.com/jlevy/tbd/blob/main/docs/project/research/current/research-2026-12-13-file-locking-and-concurrency.md.
