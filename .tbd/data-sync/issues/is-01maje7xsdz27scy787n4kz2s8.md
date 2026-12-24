---
type: is
id: is-01maje7xsdz27scy787n4kz2s8
title: "mkdir_lock: release can wrongly report a loss after faults; close the remaining review gaps (Y2, Y3, Y4, Y6, Y7)"
kind: bug
status: closed
priority: 2
version: 7
delegate: claude-code@vm
labels: []
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
hold: null
hold_until: null
created_at: 2026-12-23T21:52:13.101Z
updated_at: 2026-12-24T11:04:00.304Z
started_at: 2026-12-24T00:04:52.563Z
closed_at: 2026-12-24T11:04:00.304Z
close_reason: Fixed on PR 24 (834a480, 8db086a); reviewed; CI green; real SMB verified.
resolution: null
duplicate_of: null
---
From the independent review of 5ee7042..6a3079a (all Low, evidence injected, exclusion unaffected). Y2: release() can return False although it released the lock (lost reply plus unreadable receipt), or while still holding it (direct-unlink path on a full disk, one wrong ENOENT, no recheck). Y3: an ambiguous publish plus one wrong 'absent' leaves the caller's own record behind. Y4: on SMB a try-lock can still get the spurious NotADirectoryError. Y6: 11 of 40 single reverts pass the lock tests, including two that bring back a 20 s stall on sshfs; the X15 test hangs instead of failing. Y7: remaining doc mismatches, including the Windows host name source. Waiting for strif-kgfa, whose prototype rewrites the same release code. Y1 and Y5 are fixed in 31315bf.

## Notes

Fixed on PR 24 in 834a480 and 8db086a. Y2: two rechecks before a loss, and the receipt is checked after any failed rename. Y3: acquire remembers the tokens of vanished stages, adopts <lock> if it holds one, and releases it on failure. Y4: a "not a directory" on Linux SMB that the timeout leaves no time to recheck is a LockTimeoutError. Y6/Y7: tests and docs extended.
Independent review: 834a480 (no safety defect, F1-F8), then 8db086a: ready to merge. CI green on both PRs (8db086a, 424a1e8).
Two-fault sweep, about 25,100 runs: false losses while held 196 -> 0; own locks left behind 18 -> 0.
Real SMB (VM, Linux 7.0, Samba 4.19) on 8db086a: 707 kills in 12 rounds, no blocked lock; dead holder 30/30 waiters; leaked handle recovered in 36 s with 6/6 waiters; phantom directory 3/3 (old code 0/3).
Known limits: on a full disk, an unlink that ran but reported "missing" is reported as a loss (the lock is free); an interrupt on the last line of acquire can lose the handle (older, not fixed).
mkdir_locking.py is free to edit again.
