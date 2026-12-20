---
type: is
id: is-01ma9ef1d2xt1h7v78khkx4qvj
title: "metaproc PR #141 A10 (suggestion): show uv's stderr when the installed-wheel smoke fails"
kind: bug
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
created_at: 2026-12-20T10:02:56.290Z
updated_at: 2026-12-20T10:02:56.290Z
---
Review A (https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6429533174). devtools/check_distribution.py:210-217: print e.stderr on CalledProcessError.
