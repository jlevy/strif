---
type: is
id: is-01ma7z9drhp1kymas0rcdqgqy3
title: "tbd PR #387 B8 (Low): citation and precision errors (RFC 1813 §4.5, RFC 7530 §16.27, NFSv4 clears nolock/local_lock, XNU line numbers, unpinned kernel master, filelock.FileLock)"
kind: bug
status: in_progress
priority: 3
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:29.265Z
updated_at: 2026-12-19T20:18:53.095Z
started_at: 2026-12-19T20:18:53.095Z
---
Review B finding B8, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity Low. Guideline :18-19, :125, :216-217, :223-224; brief :108, :122, :151-153, :183, :187, :193, :559. Fix the six items; pin kernel citations to a tag.
