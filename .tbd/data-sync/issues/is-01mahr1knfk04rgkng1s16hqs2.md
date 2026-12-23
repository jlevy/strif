---
type: is
id: is-01mahr1knfk04rgkng1s16hqs2
title: "[bug] btrfs no longer counts as a verified local filesystem since 5ee7042 (st_dev does not match mountinfo)"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T15:24:17.455Z
updated_at: 2026-12-23T15:36:38.087Z
started_at: 2026-12-23T15:24:17.906Z
closed_at: 2026-12-23T15:36:38.087Z
close_reason: "Fixed in 5f7b859: the mount is found by mount ID. On a real btrfs mount the lock suite passes (250 passed, 6 skipped) and both the top level and a subvolume are recognized as local."
resolution: null
duplicate_of: null
---
Found at 5ee7042 on a real btrfs loop mount (Linux 6.18). Regression from the strif-urp7 fix.

os.stat().st_dev on btrfs is an anonymous per-subvolume device (0:49), but /proc/self/mountinfo lists the superblock device (0:48). _linux_mountinfo_fstypes finds no match, so _is_verified_local_filesystem returns False. Earlier-boot reclaim is then off on btrfs, and one lock test fails there. xfs and ext4 are fine. It fails closed, so exclusion is not affected.

Fix by this session: look up the mount by mount ID (mnt_id from /proc/self/fdinfo) instead of st_dev.
