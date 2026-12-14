---
type: is
id: is-01m9tsvqkv0799kgfn357jrk6r
title: Add zero-dependency file locking module (dir_lock, local_file_lock) to strif
kind: epic
status: open
priority: 1
version: 4
labels: []
dependencies: []
child_order_hints:
  - is-01m9tsvt8jg9stv05k580cse1x
  - is-01m9tsvws0w0nt7nq3tkxwknvt
  - is-01m9tsvyg9s8bz8x24cncktmnd
created_at: 2026-12-14T17:33:30.100Z
updated_at: 2026-12-14T17:33:37.150Z
---
Upstream a clean, compact (~350-450 LOC), strictly zero-dependency (dependencies=[]) file locking module to jlevy/strif supporting Python 3.10-3.14. Grounded in primary-source research (https://github.com/jlevy/tbd/blob/main/docs/project/research/current/research-2026-12-13-file-locking-and-concurrency.md) and bundled guideline (https://github.com/jlevy/tbd/pull/387), refined from jlevy/metaproc#137 + its stacked simplification PR so metaproc (and other Python projects) can adopt strif.dir_lock / strif.local_file_lock directly.
