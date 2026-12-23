---
type: is
id: is-01mah5wpx0qjm0wwdhhr7n5f06
title: Claude Code Cloud (Linux + network drive) verification pass for strif.mkdir_lock v1.0
kind: epic
status: open
priority: 1
version: 6
labels:
  - claude-cloud
  - linux
  - network-fs
  - mkdir-lock-followup
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
child_order_hints:
  - is-01mah5wqryhhe001v96p1m2z8h
  - is-01ma7y2vy6btb0tkkckm622j6q
  - is-01mah5wrh5a825wreenzpbd6nv
created_at: 2026-12-23T10:07:02.559Z
updated_at: 2026-12-23T11:25:00.566Z
---
End-to-end Linux and live network-drive test pass designed to be executed by a Claude Code Cloud session on Linux (with a real network drive attached) once the standalone PR feat/mkdir-lock-v1 (strif-v12k) is open, then handed back to the coordinating Antigravity session before tagging strif v4.0.0 (strif-2ydv).

## Target Branch & Setup
- Repo: jlevy/strif
- Branch: feat/mkdir-lock-v1 (check bead strif-v12k for the exact PR number and commit SHA once published; do NOT run against old Layer 1 feat/file-locking).
- Always run uv with: UV_CONFIG_FILE="$PWD/uv.toml" uv run --locked ...
- First run `tbd prime` and inspect child beads under this epic. Claim each bead with `tbd start <id> && tbd sync` before starting.

## Required Handoff Format
When finished, post a structured report in both:
1. A comment on the standalone feat/mkdir-lock-v1 PR, and
2. Notes on this epic bead (and close/update child beads, then `tbd sync`).

Include:
- Exact environment: `uname -a`, Python versions, `findmnt` / `stat -f` output for both local and network-drive test directories (exact FSTYPE and mount options).
- Exact commands executed, test counts (passed/failed/skipped), and zero-violation / zero-wedge witness totals from contention + SIGKILL runs.
- Measured uncontended cycle latencies (`fsync=True` vs `fsync=False`) and `strace` syscall counts on local FS and on the network drive.
- Any defects found (file concrete bug beads under this epic with minimal repros; fix directly on a follow-up commit/PR if straightforward, otherwise flag clearly for handoff).
- Whether the Verification Boundary in `docs/mkdir-lock-reference.md` and `README.md` is ready to be updated with observed live-mount evidence.

## Notes

Ready for Claude Code Cloud pickup! Target PR: https://github.com/jlevy/strif/pull/24 (branch feat/mkdir-lock-v1, single commit 0328832c62c650aae83219dff474ecc43602ae17, tree byte-identical to Stack #23 top PR #22 @ aa80d81). Standalone verifier included at devtools/verify_network_fs.py — run: UV_CONFIG_FILE="$PWD/uv.toml" uv run --locked python devtools/verify_network_fs.py --expect-non-local <network-drive-dir> --json-out netfs-results.json (and --self-test-broken-lock).
