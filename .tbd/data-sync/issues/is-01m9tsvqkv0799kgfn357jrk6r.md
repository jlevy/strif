---
type: is
id: is-01m9tsvqkv0799kgfn357jrk6r
title: Add zero-dependency file locking module (dir_lock, local_file_lock) to strif
kind: epic
status: closed
priority: 1
version: 6
labels: []
dependencies: []
child_order_hints:
  - is-01m9tsvt8jg9stv05k580cse1x
  - is-01m9tsvws0w0nt7nq3tkxwknvt
  - is-01m9tsvyg9s8bz8x24cncktmnd
review: null
created_at: 2026-12-14T17:33:30.100Z
updated_at: 2026-12-15T01:27:49.316Z
closed_at: 2026-12-15T01:27:49.316Z
close_reason: "Design refinements (dropped local_file_lock, renamed to mkdir_lock with rationale and research links) and all Review A (A1-A8) and Review B (B1-B8) findings resolved on https://github.com/jlevy/strif/pull/17 at HEAD 49b29ca01b35c3eeb21d68c7c14750796899883d. 7/7 CI green across Ubuntu 3.10-3.14, macOS 3.14, and Windows 3.14 (https://github.com/jlevy/strif/actions/runs/49438175450). Marked dispositions posted: Review A https://github.com/jlevy/strif/pull/17#issuecomment-7719939982, Review B https://github.com/jlevy/strif/pull/17#issuecomment-7719941398. PR left unmerged pending user/final merge."
resolution: null
duplicate_of: null
---
Upstream a clean, compact (~350-450 LOC), strictly zero-dependency (dependencies=[]) file locking module to jlevy/strif supporting Python 3.10-3.14. Grounded in primary-source research (https://github.com/jlevy/tbd/blob/main/docs/project/research/current/research-2026-12-13-file-locking-and-concurrency.md) and bundled guideline (https://github.com/jlevy/tbd/pull/387), refined from jlevy/metaproc#137 + its stacked simplification PR so metaproc (and other Python projects) can adopt strif.dir_lock / strif.local_file_lock directly.

## Notes

PR #17 opened (https://github.com/jlevy/strif/pull/17, HEAD fb41efd9dc5379cd0bac7458d1c59f348bd4d71c) with src/strif/_liveness.py, src/strif/file_lock.py, re-exports in src/strif/__init__.py, README.md docs, and tests/test_file_lock.py (28 new tests; 70 passed, 1 skipped). CI green across Python 3.10-3.14 (https://github.com/jlevy/strif/actions/runs/49429948175). Epic left open pending independent PR review.
