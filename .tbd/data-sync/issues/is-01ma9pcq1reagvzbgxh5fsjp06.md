---
type: is
id: is-01ma9pcq1reagvzbgxh5fsjp06
title: "tbd PR #387 D5 (Low): four statements differ from strif's rules (missing fields, generic host names, flush, simple-lock removal)"
kind: bug
status: closed
priority: 3
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9p7k8c949xphb35yvxr9fa
hold: null
hold_until: null
created_at: 2026-12-20T12:21:28.760Z
updated_at: 2026-12-20T12:37:00.243Z
started_at: 2026-12-20T12:21:36.889Z
closed_at: 2026-12-20T12:37:00.243Z
close_reason: "Fixed in jlevy/tbd PR #387 at d859fcc7 (guideline, Python guideline) and 46e8a9f1 (brief, re-pinned to strif 5cf6ea9); head 46e8a9f188f16f954b19fb4c4017f24cc5f994b1. Confirmed by a 25-assertion text check (0 of 25 at ea77a7c0, 25 of 25 at head) and review D's runs repeated against strif 5cf6ea9."
resolution: null
duplicate_of: null
---
Review D on jlevy/tbd PR #387: https://github.com/jlevy/tbd/pull/387#pullrequestreview-6430118607. Severity Low. Files: guideline :176-177, :192-193, :294-295, :302-303. Fix: (1) missing fields: rule 6.1 says which fields may be absent on both sides; (2) generic host names: localhost and its variants, or (none), in any letter case; (3) flush: where the disk honors the flush; (4) simple lock: nothing removes it while its holder may be alive. Evidence r5, r6.
