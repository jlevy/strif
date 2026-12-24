---
type: is
id: is-01makq462b8nefj915dmbfx1ga
title: Full macOS retest of PR 24 (mkdir_lock) at 58e6850 or later
kind: task
status: open
priority: 1
version: 2
labels: []
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
created_at: 2026-12-24T09:46:42.123Z
updated_at: 2026-12-24T09:46:48.267Z
---
Requested by the user for the agent with a Mac (Antigravity). The Claude Code Cloud session has Linux only.

Full macOS retest of PR 24 (branch feat/mkdir-lock-v1), at 58e6850 or the current head if it has moved. No full local macOS run is recorded since 1249d62, which fixed the statfs buffer overflow you diagnosed on 4af59ae. GitHub's macOS jobs (Python 3.11 and 3.14) pass at 58e6850.

1. On macOS arm64, with Python 3.11 and 3.14: run the whole pytest suite and lint-check, with UV_CONFIG_FILE="$PWD/uv.toml" uv run --locked. Confirm that pytest exits normally (no exit 139) and report passed/skipped counts.
2. Run devtools/verify_network_fs.py on a local APFS directory, if it runs on macOS.
3. If an SMB or NFS share can be mounted on the Mac: the same check there. SMB on macOS has never been tested; say so if it is still untested.

Record macOS version, commit, commands and counts here. strif-ictz may still change src/strif/mkdir_locking.py: if it does, the retest must be repeated on the final head before the release. Please leave mkdir_locking.py to strif-ictz and report failures here.
