---
type: is
id: is-01ma7w6gae5xwrw7k91eet89hb
title: "PR #20 A2: qualify recommendation to replace shutil.copyfile with copyfile_atomic"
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
created_at: 2026-12-19T19:24:27.854Z
updated_at: 2026-12-19T19:28:13.967Z
started_at: 2026-12-19T19:24:34.589Z
closed_at: 2026-12-19T19:28:13.967Z
close_reason: "Fixed in 13ab755 (PR #20 review A); CI run 50529624680 green 11/11; disposition reply https://github.com/jlevy/strif/pull/20#issuecomment-7873325962"
resolution: null
duplicate_of: null
---
Medium. README.md:304. copyfile_atomic replaces the destination directory entry: mode comes from source+umask, a destination symlink is replaced rather than followed, other hard links keep old contents. Qualify the 'in most cases should' recommendation. PR https://github.com/jlevy/strif/pull/20, review A https://github.com/jlevy/strif/pull/20#pullrequestreview-6425085970, comment https://github.com/jlevy/strif/pull/20#discussion_r4988973685
