---
type: is
id: is-01ma7n4q3aeeatrwpdh8yw0pfy
title: "tbd#387: refresh the file-locking research brief for strif v4.0.0 (3.1.0 baseline, draft vocabulary, v1.0 finding, bead list, dedupe scope decision)"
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
created_at: 2026-12-19T17:21:09.225Z
updated_at: 2026-12-19T20:58:12.221Z
started_at: 2026-12-19T20:18:44.994Z
closed_at: 2026-12-19T20:58:12.221Z
close_reason: "Applied on jlevy/tbd PR #387 in b6457c2c (guideline, Python guidelines, cross-references) and 0f30ad44 (research brief): cites strif 4.0.0 or later and the mkdir_lock/v1.0 spec; CI 11/11 green at 0f30ad44 (Actions run 50537338099)."
resolution: null
duplicate_of: null
---
Target: jlevy/tbd PR #387, file `docs/project/research/current/research-2026-12-13-file-locking-and-concurrency.md` (596 lines at 91add08e). Implements `tbd-rm6u` part (1) inside #387. Apply after strif v4.0.0 is tagged (strif-2ydv).

Stale or inconsistent at 91add08e:
- L3 "last updated 2026-12-13", but the file changed in 2af9079c and 636f2d3a (2026-12-15).
- L9-11 and L522-530 list `tbd-s20n`, `tbd-iiys`, `tbd-7gvg`, metaproc#136 only; `tbd-7253` and `tbd-rm6u` are missing although the PR body's guided-review item 6 asks that they match. Add metaproc #137/#138 (Stack #139).
- L14, L438-442: strif baseline `3.1.0` and `src/strif/strif.py:498-567`. Current release is v3.2.0 (2026-12-15); at v3.2.0 and PR head the code is at `atomic_output_file` `:1410-1490`, `_replace_with_recovery` `:835-865` (`staged.replace(dest)` `:857`), `_commit_with_backup` `:867-921` (`dest.replace(backup_path)` `:898`). Semantic claims (visibility only, no fsync, no Windows retry, backup absence window) still hold. Re-cite at the v4.0.0 tag.
- L192-211: staged-rename bullet uses `stage_dir/owner.json`, `.stale-<token>`.
- L365 `.reclaiming-*` and L370 `.cleanup-*` / `owner.json` come from strif's first draft (83a7999) and disagree with the guideline's `.guard-<id>` / `.clean-*` and with v1.0 (`guard-<id>`, `clean-<id>`, `lock_info.json` inside `.<name>.locktmp/`).
- L175-177 describes `strif.mkdir_lock` without naming it.
- No Git-lockfile comparison and no strif column in the matrix (L505-514).

Edits: fix the above; add a finding "Reference protocol: strif `mkdir_lock/v1.0`" (layout, record schema, how it closes each tbd and metaproc case-study defect, verification boundary, non-interoperability with `lockfile.ts`); add a strif column to the matrix; pin evidence to the tag (`blob/v4.0.0/...#L`), keep the living `blob/master` spec link in References.

Decision needed (user): `tbd-rm6u` says to remove the general research and keep only tbd-specific analysis. strif's reference doc carries the same kernel/NFS/gcsfuse claims with file names only (0 `file:line` citations; the tbd brief has 39), and its `:46` cites `fs/nfsd/svcsubs.c` where its own `:356` and the tbd brief (`:139`, `fs/lockd/svcsubs.c:76`; its kernel citations were checked against `torvalds/linux` in Review A finding A6) cite `fs/lockd/svcsubs.c`. Recommendation: cut only what strif now owns at equal or better fidelity (L165-179 rationale, L192-211 staged-rename design, the general hazard-pointer design sentences in L364-371, L276-287 SQLite) and keep the line-cited kernel/gcsfuse findings, the metaproc case study, and the atomic-write library audit, which back the guideline's reference table. `tbd-rm6u`'s keep-list is silent on those three.
