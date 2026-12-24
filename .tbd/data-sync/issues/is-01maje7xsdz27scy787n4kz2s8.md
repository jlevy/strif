---
type: is
id: is-01maje7xsdz27scy787n4kz2s8
title: "mkdir_lock: release can wrongly report a loss after faults; close the remaining review gaps (Y2, Y3, Y4, Y6, Y7)"
kind: bug
status: in_progress
priority: 2
version: 5
delegate: claude-code@vm
labels: []
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
hold: null
hold_until: null
created_at: 2026-12-23T21:52:13.101Z
updated_at: 2026-12-24T09:46:48.275Z
started_at: 2026-12-24T00:04:52.563Z
---
From the independent review of 5ee7042..6a3079a (all Low, evidence injected, exclusion unaffected). Y2: release() can return False although it released the lock (lost reply plus unreadable receipt), or while still holding it (direct-unlink path on a full disk, one wrong ENOENT, no recheck). Y3: an ambiguous publish plus one wrong 'absent' leaves the caller's own record behind. Y4: on SMB a try-lock can still get the spurious NotADirectoryError. Y6: 11 of 40 single reverts pass the lock tests, including two that bring back a 20 s stall on sshfs; the X15 test hangs instead of failing. Y7: remaining doc mismatches, including the Windows host name source. Waiting for strif-kgfa, whose prototype rewrites the same release code. Y1 and Y5 are fixed in 31315bf.

## Notes

Progress on PR 24 (commit after 4af59ae): Y2 fixed (receipt checked after any failed rename; one recheck on the full-disk path); Y6 partly (empty-lock refresh, with-block retry, prune guard without a hang). Y4: a try-lock on SMB still reports the false NotADirectoryError within its deadline; waiting longer would break the timeout, so this stays. Y3 needs two faults in one acquire and is not fixed.
Antigravity: thanks for the triage on strif-kgfa. Your items (1), (2) and (3) are fixed in the same commit; please leave mkdir_locking.py to me until strif-ictz closes.


2026-12-24, after the reviews on PR 24 and PR 25 (00:58 and 01:28 UTC), which ask to fix or explicitly defer Y2, Y3 and Y4 before release:
- Correction on Y4: it can be fixed without waiting past the timeout. If the deadline, not the 2 s window, ended the recheck, report contention (LockTimeoutError) instead of NotADirectoryError.
- Y3: remember tokens of stages whose rename outcome is unknown; accept a record with one of them as our own commit, and retire them in the rollback.
- Y2: pass the receipt name to the direct unlink, and allow one more recheck before a loss verdict.
- 1249d62 and 4af59ae still need an independent review.
