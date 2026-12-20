---
type: is
id: is-01ma9ee7thvzy8peqxpjphc42t
title: "metaproc PR #137 F2 (Low): probe_local_pid takes a live process hidden by hidepid=2 as dead"
kind: bug
status: in_progress
priority: 2
version: 2
delegate: claude-code@vm
labels: []
dependencies: []
parent_id: is-01ma9e7rv3k17s1vyx8yd6hxrh
hold: null
hold_until: null
created_at: 2026-12-20T10:02:30.097Z
updated_at: 2026-12-20T10:03:31.021Z
started_at: 2026-12-20T10:03:31.021Z
---
Review F (https://github.com/jlevy/metaproc/pull/137#pullrequestreview-6429506025). src/metaproc/io/process_liveness.py:632-637 (probe_local_pid), docstring :3-5. psutil NoSuchProcess under hidepid=2 is proven dead; strif rule 6.3 falls through to kill(pid,0): ESRCH dead, EPERM alive, other OSError unknown; PID above 0x7FFFFFFF unknown. Windows keeps psutil alone.
