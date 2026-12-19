---
type: is
id: is-01ma833bvxnjjcs0r69xn9retj
title: "metaproc: decide how runpool/host_admission.py stays in step with strif dir_lock after the strif swap (port per strif release, or a strif hook for an extra record and custom liveness)"
kind: task
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
created_at: 2026-12-19T21:25:05.021Z
updated_at: 2026-12-19T21:25:05.021Z
---
Deferred from PR jlevy/metaproc#138 review C, finding C12. After the strif swap (metaproc bead mp-mkdt) host_admission.py is the only in-repository copy of the rename, guard and prune protocol, ported by hand. Review C round 2 found two strif fixes not ported (strict lost-rename recovery and RecursionError handling, now fixed in #138 as C3 and C7) and one with the same shape as an open strif finding (torn guards, C4, now fixed). strif's public API (acquire_mkdir_lock) has no hook for an extra record or a custom liveness rule, and a slot must stay held while a recorded child outlives its owner, so slots cannot simply become strif locks. Decide: track a port for each strif release, or ask strif for that hook. Owner decision; no code change in this stack.
