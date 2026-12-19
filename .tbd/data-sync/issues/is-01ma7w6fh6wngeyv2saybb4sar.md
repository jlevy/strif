---
type: is
id: is-01ma7w6fh6wngeyv2saybb4sar
title: "PR #20 A1: keep same-filesystem requirement in atomic-write tip"
kind: bug
status: closed
priority: 2
version: 3
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7w43exmd56kvv9f1yermb3
hold: null
hold_until: null
created_at: 2026-12-19T19:24:27.045Z
updated_at: 2026-12-19T19:28:13.962Z
started_at: 2026-12-19T19:24:33.837Z
closed_at: 2026-12-19T19:28:13.962Z
close_reason: "Fixed in 13ab755 (PR #20 review A); CI run 50529624680 green 11/11; disposition reply https://github.com/jlevy/strif/pull/20#issuecomment-7873325962"
resolution: null
duplicate_of: null
---
Medium. README.md:191 (Atomic File Operations tip). Restored wording 'move it to a final location' drops the same-directory/same-filesystem requirement; cross-volume staging can leave a partial file at the final path. PR https://github.com/jlevy/strif/pull/20, review A https://github.com/jlevy/strif/pull/20#pullrequestreview-6425085970, comment https://github.com/jlevy/strif/pull/20#discussion_r4988973683
