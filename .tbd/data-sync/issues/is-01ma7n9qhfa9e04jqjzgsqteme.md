---
type: is
id: is-01ma7n9qhfa9e04jqjzgsqteme
title: "metaproc: correct stale strif references in the PR #138 body and bead mp-mkdt (file-locking.md, LOCK_OWNER_FILE_NAME, '1:1 drop-in')"
kind: task
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:53.519Z
updated_at: 2026-12-19T21:33:14.532Z
closed_at: 2026-12-19T21:33:14.532Z
close_reason: "PR-body part done: #137 and #138 bodies updated 2026-12-19 (docs/mkdir-lock-reference.md, LOCK_INFO_FILE_NAME, no '1:1 drop-in', strif.dir_lock module with unchanged function names and required release token, strif Reviews F/G and round 7, mkdir_lock.py growth 872 -> 2,158 lines). metaproc bead mp-mkdt was not edited."
resolution: null
duplicate_of: null
---
Text written before strif#17 changed its format now points at names that no longer exist at strif@43fa7b4.

- PR #138 body (stack-review block, "Follow-up beads" line): says mp-mkdt will "reference strif's docs/file-locking.md". The file is docs/mkdir-lock-reference.md.
- metaproc bead mp-mkdt: lists `LOCK_OWNER_FILE_NAME` and calls strif a "direct 1:1 drop-in for metaproc.io.mkdir_lock". The constant is `LOCK_INFO_FILE_NAME`. The API is close to drop-in (prototype shim: no caller changes); the on-disk format is not compatible with #138's (`lock_info.json` with a nested `owner` and `"format": "mkdir_lock/v1.0"`, sidecars under `.<name>.locktmp/`, base36 tokens).
- PR #138 body says the backports cover strif#17 Reviews A-E; strif has since landed Reviews F and G and has round 7 open.
- PR #138 title says "simplify"; src/metaproc/io/mkdir_lock.py grew from 872 lines at its first commit (5bbc6f4) to 2,136 at head. Worth one sentence in the body so reviewers are not surprised.

Editing the PR body and the metaproc bead needs the user's consent (metaproc policy grants are unanswered).
