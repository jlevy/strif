---
type: is
id: is-01ma7n4eez61eqtf39dmew46h3
title: "tbd#387: align the file-locking guideline with strif mkdir_lock/v1.0 after v4.0.0 (stale owner.json and sidecar names, missing format and one-protocol rules, cite strif)"
kind: task
status: closed
priority: 1
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khq0tdbjxzvc5r39pn4vm
hold: null
hold_until: null
created_at: 2026-12-19T17:21:00.383Z
updated_at: 2026-12-19T20:58:12.216Z
started_at: 2026-12-19T20:18:44.069Z
closed_at: 2026-12-19T20:58:12.215Z
close_reason: "Applied on jlevy/tbd PR #387 in b6457c2c (guideline, Python guidelines, cross-references) and 0f30ad44 (research brief): cites strif 4.0.0 or later and the mkdir_lock/v1.0 spec; CI 11/11 green at 0f30ad44 (Actions run 50537338099)."
resolution: null
duplicate_of: null
---
Target: jlevy/tbd PR #387 (`docs/file-locking-and-concurrency-guidelines`, head 91add08e), file `packages/tbd/docs/guidelines/file-locking-and-concurrency-guidelines.md`. Implements tbd bead `tbd-rm6u` part (2) inside #387 instead of a later PR. Apply only after strif v4.0.0 is tagged and on PyPI (strif-2ydv); verify every name against the tag, not PR head 43fa7b4.

Why: #387 head (2026-12-19 14:05 UTC) predates strif 3ea0a31 (14:36 UTC, `.locktmp/` layout + `mkdir_lock/v1.0`) and 43fa7b4 (16:37 UTC, `lock_info.json` + nested `owner`). Its mkdir-lock prose describes a superseded draft: `owner.json` (L131, L134, L160, L186, L191, L341), sibling sidecars `.guard-<id>` / `<lock>.stale-<token>` / `.stage-*` / `.clean-*` (L167-203, L376), and a second acquisition mode, `mkdir` + `<lock>/owner` install "via pinned `dst_dir_fd`" (L151-153), that exists only on the unmerged metaproc#137 branch (`src/metaproc/io/mkdir_lock.py:791` there); strif has no such mode and tbd `lockfile.ts:661` uses a path rename. `strif.mkdir_lock` is not named anywhere.

Edits:
1. L23-28 and L47-53: name the reference protocol `mkdir_lock/v1.0` and `strif.mkdir_lock` (strif >= 4.0.0); link the spec at https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md (strif's own canonical URL; resolves once strif#17 merges).
2. L117-212: replace the 702-word six-invariant block (L143-212) with a compact protocol-neutral invariant list that defers layout and step order to the spec, and name the two protocol families separately: staged rename (`mkdir_lock/v1.0`, exclusive lock path, preferred for new code) and `mkdir` election with owner-generation install (tbd `lockfile.ts`). Add three missing rules: (a) one protocol per lock path, and changing protocols is a compatibility change (new lock path + coordinated cutover); (b) version the record and fail closed on unknown major / missing format (no reclaim, no prune, guards block); (c) keep all protocol sidecars in one private admin directory beside the lock (`.<name>.locktmp/`), never scan the data parent. Use v1.0 names: `lock_info.json`, `stage-<id>`, `stale-<token>`, `clean-<id>`, `guard-<id>`.
3. Invariant 5 (L205-207): do not state a "~1s" Windows retry as the rule; strif retries `PermissionError` to the acquisition deadline (`mkdir_lock.py:2003-2005`) and raises `LockTimeoutError` (`:2029-2038`).
4. L254-289: note that proven-dead-only reclaim needs no stale threshold or heartbeat; scope the `stale_threshold` bounds to legacy age-gated designs; cite the v1.0 nested `owner` fields; name token-bound release as the operator path.
5. L308-311: generalize `.released-`/`.stale-` wording (one deterministic tombstone for release and quarantine).
6. L338-342: `owner.json` -> owner record; add format-compat and mixed-protocol test cases.
7. L354-362 table: Python "Portable mkdir lock" row -> `strif` >= 4.0.0 (`mkdir_lock`, `acquire_mkdir_lock`, `release_mkdir_lock`, `MkdirLock`, `LockTimeoutError`) with verified notes incl. "NFS/SMB source-verified and fault-injected, not live-mounted"; add to the TypeScript `lockfile.ts` row: "not `mkdir_lock/v1.0`; different on-disk layout; never share a lock path".
8. L364-383 checklist: add mixed-protocol, format-version, and `.gitignore` (`*.lock/`, `.*.locktmp/`) questions; drop stale sidecar names.
Target size: back under ~3,100 words (2,747 at Review A, 3,688 now).
Validation: `pnpm format:check && pnpm lint:check && pnpm build`, `node packages/tbd/dist/bin.mjs docs sync`, focused vitest (doc-references, readme-reference-tables, installed-skill-drift, integration-files, guideline-groups, guideline-budget, bundled-doc-frontmatter). Regenerate README and the three SKILL.md copies only if frontmatter `description`/`examples` change.
