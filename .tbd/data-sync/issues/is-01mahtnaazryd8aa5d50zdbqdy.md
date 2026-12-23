---
type: is
id: is-01mahtnaazryd8aa5d50zdbqdy
title: "Lock robustness: remaining low-severity review findings X9-X11, X13-X16"
kind: bug
status: closed
priority: 2
version: 3
delegate: antigravity-72e84a5c@spud10.local
labels:
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
review: null
created_at: 2026-12-23T16:10:00.415Z
updated_at: 2026-12-23T16:33:23.417Z
started_at: 2026-12-23T16:21:52.592Z
closed_at: 2026-12-23T16:33:23.417Z
close_reason: "Addressed in cdf874d on feat/mkdir-lock-v1 (PR #24): fixed X10 (keep rename_attempted=True on NotADirectoryError when stage already moved), X11 (place try immediately after acquire_mkdir_lock() in mkdir_lock()), X14 (sleep after first immediate restage retry), and X15 (switch _last_prune_guard to threading.RLock()); declined X9 (unsupported sshfs) and X13 (existing cross-user shutout wording accurate). Confirmed by test_fqkj_enotdir_after_committed_rename_restage_sleep_and_reentrant_prune_guard and 13/13 green CI (runs 51381673709, 51381673732)."
resolution: null
duplicate_of: null
---
From the PR 24 review at 5ee7042; recheck each at the current head.
X9 PermissionError after two refused renames while absent (seen on sshfs, unsupported).
X10 ENOTDIR after a rename that really executed leaves our own lock behind (injected).
X11 KeyboardInterrupt between acquire returning and the try in mkdir_lock leaves the lock held until exit.
X13 cross-user fail-fast says the holder cannot release, but direct unlink works (by reading).
X14 restage loop retries without sleeping.
X15 _last_prune_guard is a plain Lock although its comment says reentrant.
X16 smaller notes.
