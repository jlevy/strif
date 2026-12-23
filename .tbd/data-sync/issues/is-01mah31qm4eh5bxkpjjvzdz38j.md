---
type: is
id: is-01mah31qm4eh5bxkpjjvzdz38j
title: "Review Q (Layer 3): implement Q1 Linux create_time, Q3 cloned-VM earlier-boot guard, Q4 fsync=True default, Q5 foreign siblings, and Q6 full-FS release fallback"
kind: bug
status: closed
priority: 1
version: 4
delegate: antigravity-72e84a5c@spud10.local
labels: []
dependencies:
  - type: blocks
    target: is-01mah31qyj3t3qfzh22xnzg3wm
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
review: null
created_at: 2026-12-23T09:17:21.411Z
updated_at: 2026-12-23T11:24:58.519Z
started_at: 2026-12-23T10:01:22.303Z
closed_at: 2026-12-23T11:24:58.519Z
close_reason: "Delivered on Layer 3 (PR #22 @ 25eb421/aa80d81, 11/11 CI green, independently approved) and included in standalone PR #24 (0328832)."
resolution: null
duplicate_of: null
---
Layer 3 (refactor/mkdir-lock-v1-impl, PR #22): (Q1) On Linux, create_time-only comparison (start_ticks is None) never returns False (dead); add forward-btime-step regression test. (Q3) Gate earlier-boot reclaim on BOTH local-only filesystem detection (Linux statfs local magic allow-list, macOS statfs MNT_LOCAL, Windows GetDriveTypeW == DRIVE_FIXED) AND token UTC timestamp < my_boot_time - 60s, with dedicated tests. (Q4) Flip default fsync=True on mkdir_lock() and acquire_mkdir_lock() (keep fsync=False opt-out) and update README/tests. (Q5) Let holder/operator retire verified owner-<token>.json even when foreign siblings (.DS_Store, ._*, Thumbs.db) exist in <lock>/, reporting unremovable leftovers cleanly. (Q6) On .locktmp creation/entry failure (ENOSPC, EDQUOT, EACCES, EPERM) during release, fall back to token-safe unlink(<lock>/owner-<token>.json) + rmdir(<lock>), and attach token recovery __notes__ to body exceptions on release failure.
