---
type: is
id: is-01ma8d0s7ekde2jh8g0kgxjqag
title: "tbd#387 merge gate: keep the PR a draft until strif 4.0.0 final is on PyPI, then re-verify its strif text against the v4.0.0 tag"
kind: task
status: open
priority: 1
version: 1
labels: []
dependencies: []
parent_id: is-01ma84svbvvvs2ng7hc5vsr3fr
created_at: 2026-12-20T00:18:26.158Z
updated_at: 2026-12-20T00:18:26.158Z
---
From review C finding C2 (https://github.com/jlevy/tbd/pull/387#pullrequestreview-6426588045). jlevy/tbd#387 stays a draft (not ready for review) until strif 4.0.0, the final release and not a release candidate, is on PyPI and https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md resolves. Then, before marking it ready or merging: (1) check every strif-dependent statement against the v4.0.0 tag (function names mkdir_lock/acquire_mkdir_lock/release_mkdir_lock(path, *, token) and module strif.dir_lock; spec URL and Part 2 heading; format mkdir_lock/v1.0 and the owner fields pid, host, machine_id, boot_id, pidns, timens, create_time, start_ticks; layout <name>/lock_info.json and stage-/stale-/clean-/guard- in .<name>.locktmp/; timeout message and reclaim_dead=False; recovery scope including the earlier-boot rule 6.2 and 'containers never reclaim across a reboot'; same user or shared group with umask 002; cross-user fail-fast; cost figures; tested platforms; Part 1 lock-kind advice versus the guideline); (2) re-pin the brief from 'PR #17 at 45d9e49' to the v4.0.0 tag and drop its 'Pending strif 4.0.0' paragraph; (3) run the python-modern-guidelines example against the published package. Rows are listed in the PR description. Optionally do a first pass against 4.0.0rc1 while downstream projects validate it. Waits on strif-2ydv (Release strif v4.0.0).
