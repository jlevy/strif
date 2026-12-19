---
type: is
id: is-01ma7n4txg1mcjn9232q5ndanc
title: "strif#17: document token-bound operator recovery and name it in the LockTimeoutError message"
kind: task
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khq0tdbjxzvc5r39pn4vm
hold: null
hold_until: null
created_at: 2026-12-19T17:21:13.135Z
updated_at: 2026-12-19T20:01:57.255Z
started_at: 2026-12-19T20:01:48.211Z
closed_at: 2026-12-19T20:01:57.255Z
close_reason: "Fixed in PR #17 (commits 251bd00, b8491a9, ec48dde; head df4b92e, CI 11/11 green); strif-q0di item 8 deferred to strif-4nn1. Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780596"
resolution: null
duplicate_of: null
---
strif PR #17 at 43fa7b4. Found while checking tbd#387, whose guideline (L287-289) requires timeout errors to name "the inspect/clear command to run after confirming the holder is dead—never a bare instruction to delete the lock directory". strif's own message is the pattern that sentence forbids, so tbd cannot cite strif as the reference without one of the two changing.

- `src/strif/mkdir_lock.py:1890-1893` (`_format_timeout_message`): "inspect the lock directory and confirm the holder process is no longer active before removing it". Manual deletion can remove a successor's lock if the lock changed hands after the operator looked, and the module's own boundary rules forbid touching the lock directory by hand (`:44-46`).
- "Operator-only mode" / "operator recovery" appears at `mkdir_lock.py:30`, `:1933`, `docs/mkdir-lock-reference.md:299-300`, README `:378`, `:412`, `:458`, but no document says how an operator clears a lock.
- The safe path already exists. Executed on Linux 6.18 ext4, Python 3.13, against this commit: from a second process, `release_mkdir_lock(path, token="<wrong>")` returned `False` and left the lock; `release_mkdir_lock(path, token="<token from lock_info.json>")` returned `True` and left no files; a repeat returned `False`. It does not check liveness (the holder was alive in the test), so "confirm the holder is dead" stays an operator step. It matters most on shared mounts, where a crashed holder on another host is never reclaimed automatically.
- For `unexpected` states there is no API path: a `mkdir_lock/v2.0` record makes `release_mkdir_lock()` raise `OSError("refusing to release lock path ...: unsupported lock format")` (executed).

Do: add an "Operator recovery" section to README and the reference doc (valid record with dead or remote holder -> token-bound release; unexpected or foreign-format state -> stop all users, then remove `<name>/` and `.<name>.locktmp/`), and make the timeout message name the token-bound release instead of "removing it". Text-only; not release-blocking, but the message ships in v4.0.0.
