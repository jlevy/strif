---
type: is
id: is-01ma7n9p6gwstkk9s3cmntw0wx
title: "metaproc swap PR: migration note for the non-rolling lock cutover, old-format debris, and unprovable-owner recovery"
kind: task
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:52.144Z
updated_at: 2026-12-19T22:00:37.199Z
closed_at: 2026-12-19T22:00:37.199Z
close_reason: "Delivered in jlevy/metaproc#141 (draft, branch feat/adopt-strif-mkdir-lock) at 32d2ed7c: src/metaproc/docs/arch-file-io-utilities.md has a new Directory Locks section (non-rolling v0.7.0 cutover with both measured mixed-fleet failure modes, self-healing empty v0.7.0 dirs, fail-closed handling of other content, token-bound release_mkdir_lock recovery for an unprovable owner), CHANGELOG Changed entry (incl. development-build debris: owner.json, .owner/, .<name>.stage-/stale-/clean-/guard- siblings), arch-runpool.md and arch-authentication.md name strif's lock and lock_info.json, and conventions.md run-ID examples use the 6-digit fraction with a sentence that 10-digit IDs stay valid. Contract tests pin the cutover claims (tests/test_mkdir_lock.py)."
resolution: null
duplicate_of: null
---
Part of the metaproc strif swap PR. metaproc's AGENTS.md requires a migration plan when runtime artifact shapes change; lock directories are runtime artifacts.

Deliver in the swap PR:
- Rewrite the cutover note at src/metaproc/docs/arch-file-io-utilities.md:130-138 for the strif format, and add a CHANGELOG and release-note entry: the upgrade is not rolling. Stop every metaproc process (orchestrators, workers, resume daemon) that shares a run directory, `~/.metaproc/auth-pool/locks` or `METAPROC_AUTH_POOL_LOCK_DIR`, a credential pool directory, or `~/.gemini`, then upgrade all of them together.
- State the two failure modes of a mixed fleet, both measured: a new process takes a live v0.7.0 lock in 1 ms, and a v0.7.0 contender busy-spins past its timeout on a new-format lock older than 60 s.
- Say what is left behind. A leftover empty v0.7.0 lock directory heals itself (the next acquire renames over it). Anything written by an unreleased #137 or #138 build does not: `<lock>/.owner/record.json`, `<lock>/owner.json`, and siblings `.<name>.stage-*`, `.<name>.stale-*`, `.<name>.clean-*`, `.<name>.guard-*`, `.fs-clock-*`. strif fails closed on those and never prunes them, so an operator removes them while no metaproc process is running.
- Give the recovery step for a lock whose owner cannot be proven dead (another host, a preempted VM; metaproc bead mp-jq1v): read `<lock>/lock_info.json`, confirm the owner is gone, then call `release_mkdir_lock(lock_path, token=<token read>)`. Verified at strif@43fa7b4: the wrong token returns False and leaves the lock; the observed token returns True and leaves the parent directory empty.
