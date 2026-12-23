---
type: is
id: is-01mahtnb8cvs2zfdkw45g2rmz7
title: Verify or drop the 'Safe on FAT/exFAT' claim for mkdir_lock
kind: task
status: open
priority: 2
version: 1
labels:
  - mkdir-lock-followup
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
created_at: 2026-12-23T16:10:01.356Z
updated_at: 2026-12-23T16:10:01.356Z
---
README and docs/mkdir-lock-reference.md claim FAT/exFAT safety; no test or run supports it (review X6). The cloud container kernel has no FAT driver. Plan: run verify_network_fs.py on a vfat loop mount in the VM lab.
