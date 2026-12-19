---
type: is
id: is-01ma7y2y6gd0p0bftw4bp8xfgx
title: "docs: verify kernel and Git citations in mkdir-lock-reference.md against upstream source"
kind: chore
status: open
priority: 3
version: 1
labels:
  - mkdir-lock-followup
dependencies: []
created_at: 2026-12-19T19:57:28.144Z
updated_at: 2026-12-19T19:57:28.144Z
---
From bead strif-q0di items 3 and 8. Round 7 corrected the NLM citation to nlm_lookup_file in fs/lockd/svcsubs.c calling nfsd's nlm_fopen in fs/nfsd/lockd.c (removing fs/nfsd/svcsubs.c), and kept the Git core.lockfilePid claim (<target>~pid.lock, LOCK_PID_INFIX). Neither torvalds/linux nor git/git was readable from that session. Check both against the current upstream trees and fix docs/mkdir-lock-reference.md if needed.
