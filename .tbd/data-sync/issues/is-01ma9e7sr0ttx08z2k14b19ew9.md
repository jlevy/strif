---
type: is
id: is-01ma9e7sr0ttx08z2k14b19ew9
title: "metaproc #137 F6: run the real-namespace tests in CI (needs github-workflows, not granted in metaproc: ask the user)"
kind: task
status: open
priority: 3
version: 2
labels: []
dependencies: []
parent_id: is-01ma7khgpm88zctqnbqxw4fcny
created_at: 2026-12-20T09:58:59.072Z
updated_at: 2026-12-20T11:02:29.212Z
---

## Notes

Round 6 (2026-12-20). Disposition: deferred (https://github.com/jlevy/metaproc/pull/137#issuecomment-7885418917). The -rs part landed without a workflow edit: pyproject addopts = -rfEs (b59e838d). CI now prints skip reasons, which confirms the review's inference. At af07a7d1 (run 50614212073, test (3.14, pure)), tests/test_process_identity.py skips 'unshare cannot create a PID namespace here' (:531), 'unshare cannot create a time namespace here' (:576), and the hidepid=2 test 'needs root to mount a procfs with hidepid=2 and to change user' (:773). #141's tests/test_liveness_parity.py hidepid test skips there for the same reason (run 50615890062). Remaining, in .github/workflows/ci.yml: run sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0, check that unshare --map-root-user works, and set an env var that makes these tests fail instead of skip, as strif 462e2b2 does. The hidepid tests also need root (a mount and a setuid), for example via sudo. Needs github-workflows on metaproc, which is not granted.
