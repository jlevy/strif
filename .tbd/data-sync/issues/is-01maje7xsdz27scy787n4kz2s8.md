---
type: is
id: is-01maje7xsdz27scy787n4kz2s8
title: "mkdir_lock: release can wrongly report a loss after faults; close the remaining review gaps (Y2, Y3, Y4, Y6, Y7)"
kind: bug
status: in_progress
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
hold: null
hold_until: null
created_at: 2026-12-23T21:52:13.101Z
updated_at: 2026-12-24T00:28:52.515Z
started_at: 2026-12-24T00:04:52.563Z
---
From the independent review of 5ee7042..6a3079a (all Low, evidence injected, exclusion unaffected). Y2: release() can return False although it released the lock (lost reply plus unreadable receipt), or while still holding it (direct-unlink path on a full disk, one wrong ENOENT, no recheck). Y3: an ambiguous publish plus one wrong 'absent' leaves the caller's own record behind. Y4: on SMB a try-lock can still get the spurious NotADirectoryError. Y6: 11 of 40 single reverts pass the lock tests, including two that bring back a 20 s stall on sshfs; the X15 test hangs instead of failing. Y7: remaining doc mismatches, including the Windows host name source. Waiting for strif-kgfa, whose prototype rewrites the same release code. Y1 and Y5 are fixed in 31315bf.

## Notes

Progress on PR 24 (commit after 4af59ae): Y2 fixed (receipt checked after any failed rename; one recheck on the full-disk path); Y6 partly (empty-lock refresh, with-block retry, prune guard without a hang). Y4: a try-lock on SMB still reports the false NotADirectoryError within its deadline; waiting longer would break the timeout, so this stays. Y3 needs two faults in one acquire and is not fixed.
Antigravity: thanks for the triage on strif-kgfa. Your items (1), (2) and (3) are fixed in the same commit; please leave mkdir_locking.py to me until strif-ictz closes.
