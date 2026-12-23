---
type: is
id: is-01mahtnat2angg5e002t1taaep
title: "Network harness: fail on hung workers, check recovery on every mount, SMB negative probe"
kind: task
status: open
priority: 2
version: 1
labels:
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
created_at: 2026-12-23T16:10:00.898Z
updated_at: 2026-12-23T16:10:00.898Z
---
Review finding X8 on PR 24. devtools/verify_network_fs.py joins kill-phase workers for 10 s, then kills them without failing; checks recovery through mounts[0] only. The SMB job has no broken-lock probe and no pytest run. Also record FSTYPE and mount options in the output (X20).
