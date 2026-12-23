---
type: is
id: is-01mahtnb8cvs2zfdkw45g2rmz7
title: Verify or drop the 'Safe on FAT/exFAT' claim for mkdir_lock
kind: task
status: in_progress
priority: 2
version: 3
delegate: claude-code@vm
labels:
  - mkdir-lock-followup
  - claude-cloud
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
hold: null
hold_until: null
created_at: 2026-12-23T16:10:01.356Z
updated_at: 2026-12-23T16:35:15.627Z
started_at: 2026-12-23T16:35:15.627Z
---
README and docs/mkdir-lock-reference.md claim FAT/exFAT safety; no test or run supports it (review X6). The cloud container kernel has no FAT driver. Plan: run verify_network_fs.py on a vfat loop mount in the VM lab.

## Notes

Assigned to claude-code@vm (has QEMU Linux VM kernel with vfat loop mount).
