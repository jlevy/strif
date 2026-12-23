---
type: is
id: is-01maj4h064g2awr42xc3yy4ycr
title: "Samba/cifs: open() on a contended owner record can block in the kernel for minutes"
kind: task
status: open
priority: 3
version: 1
labels: []
dependencies: []
created_at: 2026-12-23T19:02:24.708Z
updated_at: 2026-12-23T19:02:24.708Z
---
Seen once on a CI runner (7.0.0-1020-azure, 8 workers on 2 SMB mounts): open(owner-<token>.json) sat in cifs wait_for_response over 70 s while others finished. 17,929 holds with 4 workers did not repeat it. timeout= cannot bound a blocked syscall, as documented. The harness now fails instead of stalling.
