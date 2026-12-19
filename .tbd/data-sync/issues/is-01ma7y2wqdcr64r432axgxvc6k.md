---
type: is
id: is-01ma7y2wqdcr64r432axgxvc6k
title: "tests/test_dir_lock.py: assert every fault injection fired and split omnibus tests"
kind: chore
status: open
priority: 3
version: 1
labels:
  - mkdir-lock-followup
dependencies: []
created_at: 2026-12-19T19:57:26.637Z
updated_at: 2026-12-19T19:57:26.637Z
---
Follow-up to PR #17 Review K finding K7. Round 7 removed the dead os.scandir scaffolding, the local_file_lock assertion, and review IDs from test names and docstrings. Remaining: make every monkeypatched fault injection assert that it fired (most already use flags such as dropped_once), and split the largest omnibus tests at their numbered sections so a failure names a behavior. Consider reducing white-box coupling (private ml._* references) where a public-API test covers the same behavior.
