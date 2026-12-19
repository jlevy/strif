---
type: is
id: is-01ma7n4vrpk1v55yavzmh8dktd
title: "strif#17: spec clarifications for other-language implementers, plus doc and export nits"
kind: task
status: closed
priority: 2
version: 4
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma7khq0tdbjxzvc5r39pn4vm
hold: null
hold_until: null
created_at: 2026-12-19T17:21:14.006Z
updated_at: 2026-12-19T20:01:57.258Z
started_at: 2026-12-19T20:01:48.213Z
closed_at: 2026-12-19T20:01:57.258Z
close_reason: "Fixed in PR #17 (commits 251bd00, b8491a9, ec48dde; head df4b92e, CI 11/11 green); strif-q0di item 8 deferred to strif-4nn1. Dispositions: https://github.com/jlevy/strif/pull/17#issuecomment-7873780596"
resolution: null
duplicate_of: null
---
strif PR #17 at 43fa7b4: items that matter once tbd's guideline points other-language implementers at the spec. None blocks the release; all are cheaper before `mkdir_lock/v1.0` is frozen by the v4.0.0 tag.

1. Liveness comparison rules are not in the spec. `docs/mkdir-lock-reference.md` §6 (`:650-675`) lists data sources but not the decision: `_probe_local_pid` (`mkdir_lock.py:473-512`) treats a live PID as dead when `start_ticks` differ (`:504-505`) or `create_time` differs by more than `_CREATE_TIME_TOLERANCE_S = 1.0` (`:160`, `:506-511`). A foreign implementation that records an imprecise non-null `create_time` or `start_ticks` would be judged recycled and reclaimed while alive. State the rules normatively and require `null` when a field cannot be computed exactly as specified.
2. Field sources are defined by Python calls (`platform.node()` at `:485` and `:658`, `os.getpid()`, `secrets.randbits`) and the protocol rules name private helpers. Define `owner.host` and the other fields in OS terms for ports.
3. `docs/mkdir-lock-reference.md:46` cites `fs/nfsd/svcsubs.c`; the same doc's reference list (`:356`) and the tbd research brief cite `fs/lockd/svcsubs.c`. Not checked against the kernel tree from this session.
4. `LOCK_FORMAT_VERSION` and `LOCK_QUARANTINE_RETENTION_S` are in `mkdir_lock.__all__` (`mkdir_lock.py:90-101`) but not re-exported from `src/strif/__init__.py` (`:4-13`, `:58-66`), against the repo's export rule in AGENTS.md; the reference doc cites `LOCK_FORMAT_VERSION` at `:390`.
5. "under a millisecond" (`docs/mkdir-lock-reference.md:100`, matrix "sub-ms" `:308`): measured here on Linux 6.18 ext4, Python 3.13, three runs of 2,000 uncontended acquire+release cycles: median 0.89-0.93 ms, p90 1.09-1.32 ms, p99 1.66-2.06 ms. True at the median only; say "about a millisecond".
6. `https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md` is hard-coded five times in `mkdir_lock.py` and will be linked from tbd's bundled guideline. The file was renamed inside this PR (43fa7b4, from `docs/file-locking.md`). Treat the path as a stable public URL from v4.0.0 on.
7. README links the spec with relative paths (`README.md:416`, `:592`, `:610`, `docs/mkdir-lock-reference.md`). `pyproject.toml:14` publishes `README.md` as the PyPI description with no link rewriting, so on pypi.org those links resolve under `pypi.org/project/strif/` and 404. Use the absolute `blob/master` URL there, as the docstrings do.
8. Could not be checked from this session (`git/git` and `torvalds/linux` are not readable here): the kernel path in item 3, and `docs/mkdir-lock-reference.md:121` (optional Git `core.lockfilePid` writing `<target>~pid.lock`). Confirm both against the cited sources before the tag.
