---
type: is
id: is-01ma7w6h39d1amg0kdceyf0n2p
title: "PR #20 A3: use None sentinel for AtomicVar one-time init example"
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
created_at: 2026-12-19T19:24:28.649Z
updated_at: 2026-12-19T19:28:13.969Z
started_at: 2026-12-19T19:24:35.367Z
closed_at: 2026-12-19T19:28:13.969Z
close_reason: "Fixed in 13ab755 (PR #20 review A); CI run 50529624680 green 11/11; disposition reply https://github.com/jlevy/strif/pull/20#issuecomment-7873325962"
resolution: null
duplicate_of: null
---
Low. README.md:425. 'if not lazy_var:' uses AtomicVar.__bool__, so a valid falsey value (empty list) reruns the loader. Use 'if lazy_var.value is None:'. PR https://github.com/jlevy/strif/pull/20, review A https://github.com/jlevy/strif/pull/20#pullrequestreview-6425085970, comment https://github.com/jlevy/strif/pull/20#discussion_r4988973693
