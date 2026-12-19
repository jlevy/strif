---
type: is
id: is-01ma7z9a0d0aexfwf6vx948bkb
title: "tbd PR #387 B4 (Medium): SMB and NFS behavior of staged rename asserted without evidence or labels"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7z0ze7pjybragsx3gfc8yq
hold: null
hold_until: null
created_at: 2026-12-19T20:18:25.421Z
updated_at: 2026-12-19T20:18:49.883Z
started_at: 2026-12-19T20:18:49.883Z
---
Review B finding B4, https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426115386. Severity Medium. Guideline :50-52, :119-120, :140-141; brief :66-81, :192-198, :226-229, :501-503, :547-549. Fix: label SMB/NFS statements source-inferred and untested in guideline and brief; add SMB to verification boundary with sources (RFC 1813 §3.3.14, RFC 7530 §16.27, Linux cifs_rename2) or remove claims; replace 'works identically'; macOS rename experiment not listed.
