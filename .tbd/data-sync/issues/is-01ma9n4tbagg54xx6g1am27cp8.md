---
type: is
id: is-01ma9n4tbagg54xx6g1am27cp8
title: "metaproc resume-daemon: keep env snapshots from carrying another place's STRIF_LOCK_INSTANCE_ID"
kind: bug
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01ma9cn36v424kd982y9q0rp7c
created_at: 2026-12-20T11:59:41.418Z
updated_at: 2026-12-20T11:59:41.418Z
---
metaproc `commands/resume_daemon.py` re-dispatches a checkpoint with `env.update(env_snapshot)`, where the snapshot is the JSON file named by the checkpoint's `env_snapshot_ref` (`dispatch/retry_later.py`, `write_checkpoint(..., env_snapshot=...)`). The snapshot drops only names that look secret.

Since metaproc PR #141 (head 0399ba7), leases and host slots record strif's `STRIF_LOCK_INSTANCE_ID` and treat a holder under the reader's own id in another boot or PID namespace as dead. A snapshot written in one place (pod A) and replayed by a daemon in another (pod B) would give the re-dispatched child pod A's id while pod A may still be live. That breaks strif's Instance ID contract: one live run per id.

Latent: no production code writes a checkpoint with an env snapshot today (only tests call `write_checkpoint` with one). Fix when one appears: drop `STRIF_LOCK_INSTANCE_ID` from snapshots on write, or on replay keep the daemon's own value. Add a test.
