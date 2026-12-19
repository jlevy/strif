---
type: is
id: is-01ma7n9mptman2g9045cfpcm4f
title: "metaproc: hold the next release until the strif swap lands, so deployments take one lock-format cutover (v0.7.0 to mkdir_lock/v1.0)"
kind: task
status: open
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:50.618Z
updated_at: 2026-12-19T22:01:01.163Z
---
Released metaproc v0.7.0 locks with a bare `mkdir` (empty directory, age-based reclaim after 60 s). #138 writes `<lock>/owner.json` with sibling sidecars. strif `mkdir_lock/v1.0` writes `<lock>/lock_info.json` with `.<name>.locktmp/`. No two of the three interoperate.

Measured on local ext4 with separate processes per version (scratch probes, strif@43fa7b4, metaproc main and 42b507d):
- Live v0.7.0 holder, strif or #138 contender: the contender acquires in 1 ms because `rename` replaces the empty directory. Mutual exclusion is lost.
- Live strif or #138 holder older than 60 s, v0.7.0 contender with a 1.5 s timeout: the contender busy-spins past its timeout (6.0 s wall, 5.97 s CPU when stopped). The lock is not stolen.
- Live #138 holder vs strif contender, and the reverse: timeout ("lock directory is missing lock_info.json" / "... owner.json"). Safe.
- Crashed #138 holder vs strif contender, and the reverse: never reclaimed. An operator has to remove the lock.

If a metaproc release ships #138's format, deployments take two non-rolling cutovers and keep #138-format debris that strif never prunes.

Action: do not tag a metaproc release between merging Stack #139 and the strif swap PR. Release notes for that release state the non-rolling cutover.

## Notes

2026-12-19: jlevy/metaproc#141 (layer 3 on #138) states the hold in a WARNING block at the top of its body: tag no metaproc release between merging #137/#138 and #141, and land the stack as a whole. Its CHANGELOG Changed entry carries the non-rolling cutover text for the next release notes. Close when the stack (including #141) has merged with no release in between.
