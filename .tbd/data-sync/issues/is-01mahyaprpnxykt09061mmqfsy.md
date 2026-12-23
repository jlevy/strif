---
type: is
id: is-01mahyaprpnxykt09061mmqfsy
title: "mkdir_lock: acquire can raise NotADirectoryError on contended Linux SMB (recheck window shorter than the attribute cache)"
kind: bug
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
hold: null
hold_until: null
created_at: 2026-12-23T17:14:06.998Z
updated_at: 2026-12-23T19:20:38.520Z
started_at: 2026-12-23T17:14:07.532Z
closed_at: 2026-12-23T19:20:38.519Z
close_reason: "Fixed in c822e72 (PR #24) and PR #25; ENOTDIR cause is inferred, not reproduced in 17,929 further holds. Report posted on PR #24."
resolution: null
duplicate_of: null
---
CI SMB job on PR #25 bf6f1c2 (lock code cdf874d, kernel 7.0.0-1020-azure): overlap oracle 152/160 holds, 0 overlaps, one worker got NotADirectoryError from os.rename(stage, lock). The previous commit had the same source and passed, so it is intermittent. _lstat_dir_or_recheck_smb rechecks for about 30 ms; mounts use actimeo=1. Cause not yet proven; reproducing in a VM.
