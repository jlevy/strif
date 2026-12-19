---
type: is
id: is-01ma7n4qtz42xjrabrbn8rsga1
title: "tbd#387: add strif.mkdir_lock to the Python guidelines and fix stale lock cross-references in four other files"
kind: task
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khq0tdbjxzvc5r39pn4vm
hold: null
hold_until: null
created_at: 2026-12-19T17:21:09.982Z
updated_at: 2026-12-19T20:58:12.223Z
started_at: 2026-12-19T20:18:45.838Z
closed_at: 2026-12-19T20:58:12.223Z
close_reason: "Applied on jlevy/tbd PR #387 in b6457c2c (guideline, Python guidelines, cross-references) and 0f30ad44 (research brief): cites strif 4.0.0 or later and the mkdir_lock/v1.0 spec; CI 11/11 green at 0f30ad44 (Actions run 50537338099)."
resolution: null
duplicate_of: null
---
Target: jlevy/tbd PR #387, secondary files. Apply with the guideline update, after strif v4.0.0 ships.

1. `packages/tbd/docs/guidelines/python-modern-guidelines.md`: after "Always Atomically Publish Files Completed in One Operation" (L36-70) add a short section on cross-process locking: use `strif.mkdir_lock` (strif >= 4.0.0), do not use `fcntl.flock` / `fcntl.lockf` / `filelock` / `portalocker`, with one example pairing `mkdir_lock` and `atomic_write_text`; point to `file-locking-and-concurrency-guidelines`. Note that a fresh strif release is inside the 14-day cool-off this bundle mandates (`supply-chain-hardening`), so say "package-scoped exception or wait".
2. `packages/tbd/docs/guidelines/python-rules.md` L94-98: add one bullet beside the Strif atomic-write bullet for `mkdir_lock`.
3. `packages/tbd/docs/guidelines/filesystem-rules.md` L25: "(Strif atomic-output helpers)" -> include `mkdir_lock`.
4. `packages/tbd/docs/shortcuts/standard/review-code-correctness.md` L61-63: "(lock-free layouts, single-host versus shared-mount locks, stale-reclaim invariants, and lease fencing)" still reflects the framing that commit 2af9079c reversed; reword to the portable-mkdir-lock default and discouraged OS advisory locks. This one does not depend on strif and can be fixed now.
5. `docs/docs-overview.md` L97-100: mention the strif `mkdir_lock/v1.0` reference in the research-brief entry.
No frontmatter description changes are needed, so README and SKILL.md regeneration should not be required; confirm with `installed-skill-drift.test.ts` and `readme-reference-tables.test.ts`.
