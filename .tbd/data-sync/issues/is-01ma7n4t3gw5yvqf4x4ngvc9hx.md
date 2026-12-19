---
type: is
id: is-01ma7n4t3gw5yvqf4x4ngvc9hx
title: "strif#17: reset in-process release locks in forked children (reproduced child deadlock in release_mkdir_lock)"
kind: task
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khq0tdbjxzvc5r39pn4vm
hold: null
hold_until: null
created_at: 2026-12-19T17:21:12.304Z
updated_at: 2026-12-19T20:01:57.248Z
started_at: 2026-12-19T20:01:48.208Z
closed_at: 2026-12-19T20:01:57.248Z
close_reason: "Fixed in PR #17 (commits 251bd00, b8491a9, ec48dde; head df4b92e, CI 11/11 green); strif-q0di item 8 deferred to strif-4nn1. Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780596"
resolution: null
duplicate_of: null
---
strif PR #17 at 43fa7b4. `src/strif/mkdir_lock.py:142-143` defines module-level `_RELEASE_LOCKS_GUARD = threading.Lock()` and `_RELEASE_LOCKS`; `_serialize_in_process_release` (`:808-828`) holds a per-path `threading.Lock` for the whole of `release_mkdir_lock` (`:2188`), including filesystem I/O. Nothing resets them after `fork()`: `os.register_at_fork` appears nowhere in `src/` or `tests/`.

Reproduced (Linux 6.18 ext4, Python 3.13.18, module at 43fa7b4 loaded by path): one thread is inside `release_mkdir_lock(path)` (one filesystem call delayed) when another thread calls `os.fork()`. The child acquires `path` normally, then blocks forever in its own `release()`; `faulthandler` shows it at `mkdir_lock.py:820` (`with guard:`) under `release_mkdir_lock` `:2188`. Because the child is a live PID holding the on-disk lock, the parent's next acquire fails with `LockTimeoutError: ... held by pid=<child>` and no waiter can reclaim it until the child is killed. With `os.register_at_fork(after_in_child=...)` rebinding `_RELEASE_LOCKS_GUARD` and clearing `_RELEASE_LOCKS`, the same run completes (child exit 0).

Scope: needs a fork from a multi-threaded process while a release of the same path is in flight (or while `_RELEASE_LOCKS_GUARD` is held, for any path). CPython 3.12+ prints a DeprecationWarning for such forks, and the `multiprocessing` default on Linux is `fork` through 3.13. Result is a hang, not a double holder.

Why it matters for tbd#387: the guideline states this as invariant 6 ("never held across `fork()`, and reset in child processes"), and the research brief lists the same omission as a metaproc defect (`_owned_lease_tokens` with no `os.register_at_fork` reset). Citing strif as the verified reference would contradict both. metaproc#137 added exactly this reset for its own state (`src/metaproc/io/orchestrator_lease.py:71-72` on that branch), so swapping in strif's lock without it would reintroduce the class of defect filed as metaproc#136.

Do: register the reset in `mkdir_lock.py` and add a POSIX-only fork test.
