---
type: is
id: is-01ma7waxbnba52rykx9bc2qkd7
title: "PR #17 K5: NFS/SMB-safe headline claim not live-verified; suspected SMB EACCES-as-contention gap"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma7kdjp1623e7sb7chjvgc7e
created_at: 2026-12-19T19:26:52.277Z
updated_at: 2026-12-19T19:26:52.277Z
---
PR #17 finding K5 (Medium) from https://github.com/jlevy/strif/pull/17#pullrequestreview-6425328077
Location: README.md:42-44,363-364; src/strif/mkdir_lock.py:2295,2029-2039
Round 7 at head 43fa7b42e6a68db5953396079a2acdd6dde9b35d. See the review body/inline comment for reproduction and suggested fix.
