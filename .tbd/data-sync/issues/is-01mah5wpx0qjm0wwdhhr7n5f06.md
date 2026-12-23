---
type: is
id: is-01mah5wpx0qjm0wwdhhr7n5f06
title: Claude Code Cloud (Linux + network drive) verification pass for strif.mkdir_lock v1.0
kind: epic
status: open
priority: 1
version: 10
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
updated_at: 2026-12-23T12:53:22.130Z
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

Ready for Claude Code Cloud (Linux + real network drive) verification pass!
Target PR: https://github.com/jlevy/strif/pull/24 (branch feat/mkdir-lock-v1, single clean commit 1e8705e135952cc39d54950448c915279da2d1fa).

ALREADY VERIFIED GREEN IN CI (run 51335897175, 13/13 checks green):
- 11/11 local OS CI (Linux Python 3.11-3.15 + real unshare namespaces, macOS 3.11/3.14, Windows 3.11/3.14, lint/typecheck, build smoke).
- Live loopback default-option NFSv4.2 (2 nosharecache mounts: 160/160 oracle, 358 holds / 46 SIGKILLs, 0 overlaps, 215/215 lock pytest).
- Live loopback default-option NFSv3 (2 nosharecache mounts: 160/160 oracle, 469 holds / 48 SIGKILLs, 0 overlaps).
- Live loopback default-option SMB 3.0 (2 nosharesock mounts + noserverino: 260/260 oracle, 335 holds / 83 SIGKILLs, 0 overlaps).

WHAT REMAINS FOR CLAUDE CODE CLOUD TO CONFIRM DONE BEFORE v4.0.0:
1. Run devtools/verify_network_fs.py --expect-non-local <cloud-network-drive-dir> --processes 6 --holds 40 --sigkill-seconds 10 --json-out cloud-netfs.json (plus --self-test-broken-lock) on the REAL attached cloud network drive, recording exact findmnt/stat -f FSTYPE and mount options.
2. Run pytest tests/test_mkdir_locking.py --basetemp=<cloud-network-drive-dir>/pytest-tmp -v on the real cloud network drive (triaging any local-only assumptions like Q3 earlier-boot reclaim).
3. Run strif-8kcp local Linux checks: strace -c syscall counts + uncontended fsync=True vs fsync=False latency on both local FS and cloud network drive, plus loopback ext4 power-cut check if root/loopback is available.
4. Post structured results on PR #24 and close/update child beads (strif-8kcp, strif-3gkl, strif-i9v1), updating Verification Boundary in docs/mkdir-lock-reference.md and README.md ONLY if a new real-network-drive quirk or new mount type (e.g. EFS/Filestore/9p/virtiofs/FUSE) is observed, then run tbd sync.
