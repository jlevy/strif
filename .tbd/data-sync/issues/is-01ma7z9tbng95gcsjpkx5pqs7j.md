---
type: is
id: is-01ma7z9tbng95gcsjpkx5pqs7j
title: "tbd lockfile.ts does not meet the file-locking guideline invariants: unguarded .released-<token> release target, no hazard guards for tombstone pruning, no FIFO or reparse-point refusal (file in tbd tracker, extend tbd-7253)"
kind: task
status: closed
priority: 3
version: 2
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
created_at: 2026-12-19T20:18:42.164Z
updated_at: 2026-12-19T20:59:16.051Z
closed_at: 2026-12-19T20:59:16.051Z
close_reason: Copied to tbd tracker as tbd-msof (synced)
resolution: null
duplicate_of: null
---
Gap tracked from tbd PR #387 review B finding B2 (https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386). packages/tbd/src/utils/lockfile.ts:560-565 releases by renaming to a separate ${lockPath}.released-<token> path with no hazard guard; tombstone pruning (doctor.ts clearableLockSidecars) has no hazard guards; no FIFO (O_NONBLOCK + S_ISREG) or NTFS reparse-point refusal. tbd-7253 (tbd tracker) covers only lstat, .released-* enumeration, and timeout holder metadata. Action: copy this into the tbd tracker (extend tbd-7253 or a new bead) from a checkout that can tbd sync the tbd repo; this strif-tracker bead exists because the PR #387 addressing agent could not sync the tbd tracker. Waits on: a tbd runtime PR (outside docs PR #387).
