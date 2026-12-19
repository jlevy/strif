---
type: is
id: is-01ma7z9drhp1kymas0rcdqgqy3
title: "tbd PR #387 B8 (Low): citation and precision errors (RFC 1813 §4.5, RFC 7530 §16.27, NFSv4 clears nolock/local_lock, XNU line numbers, unpinned kernel master, filelock.FileLock)"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:29.265Z
updated_at: 2026-12-19T20:58:11.347Z
started_at: 2026-12-19T20:18:53.095Z
closed_at: 2026-12-19T20:58:11.347Z
close_reason: "Fixed on jlevy/tbd PR #387 in b6457c2c (guideline, secondary docs, skill copies) and 0f30ad44 (research brief); CI 11/11 green at 0f30ad44 (Actions run 50537338099 + DeepSource: Secrets). Disposition reply: https://github.com/jlevy/tbd/pull/387#issuecomment-7874581079. B2's lockfile.ts gap stays open as strif-qpfi."
resolution: null
duplicate_of: null
---
Review B finding B8, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity Low. Guideline :18-19, :125, :216-217, :223-224; brief :108, :122, :151-153, :183, :187, :193, :559. Fix the six items; pin kernel citations to a tag.
