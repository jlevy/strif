---
type: is
id: is-01maj4gzqgb691bwxppf8yh99q
title: "mkdir_lock: on a very slow SMB server, release can report EIO although the lock is then free"
kind: bug
status: open
priority: 3
version: 1
labels: []
dependencies: []
created_at: 2026-12-23T19:02:24.240Z
updated_at: 2026-12-23T19:02:24.240Z
---
Seen on an emulated VM (kernel 7.0, Samba on loopback, 6 workers) at c822e72: 9 releases raised EIO from the direct unlink, yet other workers went on to acquire. Not seen in 17,929 holds on a CI runner. Errs on the safe side: the caller sees a failure, not a false success. Check whether the unlink had already taken effect (delete pending) when the error was raised.
