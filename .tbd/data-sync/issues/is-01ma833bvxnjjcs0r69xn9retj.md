---
type: is
id: is-01ma833bvxnjjcs0r69xn9retj
title: "metaproc: decide how runpool/host_admission.py stays in step with strif dir_lock after the strif swap (port per strif release, or a strif hook for an extra record and custom liveness)"
kind: task
status: open
priority: 3
version: 2
labels: []
dependencies: []
parent_id: is-01ma7zfy44j0dwd361w5qw51jw
created_at: 2026-12-19T21:25:05.021Z
updated_at: 2026-12-19T22:00:59.850Z
---
Deferred from PR jlevy/metaproc#138 review C, finding C12. After the strif swap (metaproc bead mp-mkdt) host_admission.py is the only in-repository copy of the rename, guard and prune protocol, ported by hand. Review C round 2 found two strif fixes not ported (strict lost-rename recovery and RecursionError handling, now fixed in #138 as C3 and C7) and one with the same shape as an open strif finding (torn guards, C4, now fixed). strif's public API (acquire_mkdir_lock) has no hook for an extra record or a custom liveness rule, and a slot must stay held while a recorded child outlives its owner, so slots cannot simply become strif locks. Decide: track a port for each strif release, or ask strif for that hook. Owner decision; no code change in this stack.

## Notes

2026-12-19: after jlevy/metaproc#141 (draft, layer 3 on #138), runpool/host_admission.py and io/_lock_fs.py are the only in-repo copy of the rename/guard/prune protocol; #141 keeps them unchanged as metaproc code and does not decide this. Still an owner decision (port per strif release vs a strif hook for an extra record and custom liveness); #141's body lists it under future work.
