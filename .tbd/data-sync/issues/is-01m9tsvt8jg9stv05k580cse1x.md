---
type: is
id: is-01m9tsvt8jg9stv05k580cse1x
title: Implement zero-dependency stdlib scoped process liveness helper (_liveness.py)
kind: task
status: closed
priority: 1
version: 4
delegate: antigravity-ace24e89@macbookpro
labels: []
dependencies:
  - type: blocks
    target: is-01m9tsvws0w0nt7nq3tkxwknvt
parent_id: is-01m9tsvqkv0799kgfn357jrk6r
hold: null
hold_until: null
review: null
created_at: 2026-12-14T17:33:32.796Z
updated_at: 2026-12-15T00:33:01.670Z
started_at: 2026-12-15T00:07:20.359Z
closed_at: 2026-12-15T00:33:01.669Z
close_reason: Implemented, verified locally across Python 3.10-3.14, and CI green on https://github.com/jlevy/strif/pull/17 (HEAD fb41efd9dc5379cd0bac7458d1c, run https://github.com/jlevy/strif/actions/runs/49429948175).
resolution: null
duplicate_of: null
---
Pure-stdlib scoped process identity and liveness helper (no psutil): host + boot_id + Linux pidns + pid + process start_time. Linux: /proc/sys/kernel/random/boot_id, /proc/self/ns/pid, /proc/<pid>/stat (zombie 'Z' + starttime ticks), os.kill(pid, 0) (ESRCH dead, EPERM fail-closed alive). macOS: ctypes sysctlbyname('kern.bootsessionuuid') + sysctl(CTL_KERN, KERN_PROC, KERN_PROC_PID, pid) kinfo_proc (p_starttime + SZOMB, zero subprocesses) + os.kill(pid, 0). Windows: ctypes kernel32 OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) + GetExitCodeProcess + GetProcessTimes + boot session (NEVER os.kill(pid, 0), which sends CTRL_C_EVENT in CPython). Fail closed (None) on missing/mismatched scope or unsupported OS; tolerate +-5s on boot:<int> fallbacks. Reference: https://github.com/jlevy/tbd/blob/main/docs/project/research/current/research-2026-12-13-file-locking-and-concurrency.md.
