---
type: is
id: is-01mah5wpx0qjm0wwdhhr7n5f06
title: Claude Code Cloud (Linux + network drive) verification pass for strif.mkdir_lock v1.0
kind: epic
status: open
priority: 1
version: 32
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
  - is-01mahg6t1v9r5nee4yztzpjqad
  - is-01mahg6teh7sd6hay8v4008y2d
  - is-01mahgndq0stwr5jg8s58ha59r
  - is-01mahkmp556pz8jx020vqaj3nk
  - is-01mahgy310yzmzwy5vksqqa290
  - is-01mahm1yyg6f4er5g3938t2kwb
  - is-01mahmbras6xk545rabj4sb5x9
  - is-01mahmq3bq7t1w9r3qa2fe7aca
  - is-01mahmq3q8ryr832v9aeaqa3ac
  - is-01mahn8s7h4ese1e6ynns5wrzv
  - is-01mahr1knfk04rgkng1s16hqs2
  - is-01mahtg5vyd47x8t0vaax39zj6
  - is-01mahtn9wqw4qmvw7tb6qznew0
  - is-01mahtnaazryd8aa5d50zdbqdy
  - is-01mahtnat2angg5e002t1taaep
  - is-01mahtnb8cvs2zfdkw45g2rmz7
  - is-01makq462b8nefj915dmbfx1ga
  - is-01makvhr5dca5s69cd8qap2w8r
created_at: 2026-12-23T10:07:02.559Z
updated_at: 2026-12-24T11:04:00.941Z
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
Target PR: https://github.com/jlevy/strif/pull/24 (branch feat/mkdir-lock-v1, single clean commit b3656e313a8741b30324dcc888bc177f818e4ddb).

ALREADY VERIFIED GREEN IN CI (13/13 checks green):
- 11/11 local OS CI (Linux Python 3.11-3.15 + real unshare namespaces, macOS 3.11/3.14, Windows 3.11/3.14, lint/typecheck, build smoke).
- Live loopback default-option NFSv4.2 (2 nosharecache mounts + 215/215 lock pytest).
- Live loopback default-option NFSv3 (2 nosharecache mounts).
- Live loopback default-option SMB 3.0 (2 nosharesock mounts + noserverino).

WHAT REMAINS FOR CLAUDE CODE CLOUD TO CONFIRM DONE BEFORE v4.0.0:
1. Run devtools/verify_network_fs.py --expect-non-local <cloud-network-drive-dir> --processes 6 --holds 40 --sigkill-seconds 10 --json-out cloud-netfs.json (plus --self-test-broken-lock) on the REAL attached cloud network drive, recording exact findmnt/stat -f FSTYPE and mount options.
2. Run pytest tests/test_mkdir_locking.py --basetemp=<cloud-network-drive-dir>/pytest-tmp -v on the real cloud network drive (triaging any local-only assumptions like Q3 earlier-boot reclaim).
3. Run strif-8kcp local Linux checks: strace -c syscall counts + uncontended fsync=True vs fsync=False latency on both local FS and cloud network drive, plus loopback ext4 power-cut check if root/loopback is available.
4. Post structured results on PR #24 and close/update child beads (strif-8kcp, strif-3gkl, strif-i9v1), updating Verification Boundary in docs/mkdir-lock-reference.md and README.md ONLY if a new real-network-drive quirk or new mount type (e.g. EFS/Filestore/9p/virtiofs/FUSE) is observed, then run tbd sync.

---

## Linux verification pass: local checks pass, cloud network drive not tested

**The real cloud network-drive run (`strif-3gkl`) did not happen.** This cloud container has no network drive mounted. Every writable path is on `/dev/vda` (a virtio disk formatted as ext4) or tmpfs, and the kernel has no NFS or CIFS client. If that disk is network-backed by the host, the lock code still sees plain ext4. `strif-3gkl` and `strif-i9v1` stay open, so `v4.0.0` is still blocked.

### Environment

- `Linux vm 6.18.44-fc-v5705 x86_64`, Python 3.13.18, uv 0.13.10, 4 vCPUs, root
- ext4: `/dev/vda`, `rw,relatime,discard,nobarrier,...`, statfs `0xef53`
- tmpfs: `/dev/shm`, statfs `0x1021994`
- overlayfs: lower and upper on that ext4, statfs `0x794c7630`

Measurements below ran at `06f24ee`. The only later source change (`b3656e3`) is gated to SMB mounts; the pytest suites were rerun on top of it.

### Results

| Check | Result |
| --- | --- |
| Full pytest on ext4, at `89dee6e` content | 439 passed, 7 skipped, 0 failed; namespace tests required and run |
| Lock pytest on overlayfs / bindfs, same content | 245 passed, 7 skipped on each |
| Lock pytest on tmpfs, at `06f24ee` | 245 passed, 6 skipped |
| `SIGKILL` witness, 8 processes × 1 thread, 25 s each on ext4 / tmpfs / overlayfs | 13,703 holds, 694 kills, 0 violations, recovery 4.3–8.8 ms |
| `SIGKILL` witness, 4 processes × 4 threads, same filesystems | 12,698 holds, 680 kills, 0 violations, recovery 16.1–21.7 ms |
| `verify_network_fs.py` on ext4 (6 processes, 40 holds, 10 s) | 240/240 oracle; 807 holds, 78 kills, 0 overlaps |
| Broken-lock negative probe on ext4 | Detected, 67 overlaps |

Each witness run used both a non-blocking kernel `flock` and a `CLOCK_MONOTONIC` interval oracle. No acquire timed out or errored.

The 4 × 4 runs miss the 10 ms recovery target in `strif-8kcp`. They ended with about 800 leftover `stage-*` directories, at most one per killed thread; these are pruned after 300 s.

**Power cut** (loopback ext4, `EXT4_IOC_SHUTDOWN` with no journal flush, then remount; 40 locks per case):

| | Cut immediately | Cut after 2.5 s |
| --- | --- | --- |
| `fsync=True` | 39 intact, 1 lock absent | 40 intact |
| `fsync=False` | 40 locks absent | **40 zero-byte owner records** |

**Uncontended cycle** (median of 400, two rounds; syscalls from `strace -c`):

| | `fsync=True` | `fsync=False` | Syscalls per cycle, true / false |
| --- | --- | --- | --- |
| ext4 | 2.7–3.1 ms | 1.2–1.7 ms | 54 / 50 |
| tmpfs | 0.24–0.27 ms | 0.33–0.41 ms | 50 / 46 |
| overlayfs | 2.3–3.3 ms | 1.3–1.5 ms | 54 / 50 |

A contention poll costs roughly 29 syscalls.

**Live Q probes:** Q1, Q3, Q5, Q6 (tmpfs inode exhaustion), Q7 and Q12 behaved as specified. For Q13, inspection under `EMFILE` reports `io_error` and the lock is not reclaimed, but `acquire` raises `OSError(EMFILE)` rather than a timeout with `holder_state="unknown"`, because it cannot create its own stage file.

### FUSE mounts (extra; not a substitute for the cloud drive)

`verify_network_fs.py --expect-non-local --processes 6 --holds 40 --sigkill-seconds 10`:

| | Oracle | `SIGKILL` stress | Cycle, fsync true / false |
| --- | --- | --- | --- |
| bindfs, one mount | 240/240, 0 overlaps | 483 holds, 79 kills, 0 overlaps | 9.9 / 2.0 ms |
| sshfs, two mounts over a local SFTP pipe | 240/240, 0 overlaps | 669 holds, 79 kills, 0 overlaps | 12.4 / 10.5 ms |

The lock pytest suite had 9 failures on sshfs (`strif-2000`), so sshfs should not be listed as verified.

### Defects

1. **SMB acquire raised `NotADirectoryError` under contention.** The SMB job failed this way on `06f24ee` ([run 51337610822](https://github.com/jlevy/strif/actions/runs/51337610822)), so that commit was not 13/13 green. `b3656e3` already fixes it; `89dee6e` adds a regression test.
2. **SMB `release()` has the same gap (`strif-13by`, open).** The `b3656e3` recheck covers acquire only. With one stale reading simulated, `release()` raises and the lock stays held. Not seen on a live mount.
3. **The live earlier-boot reclaim test failed on overlayfs and bindfs.** Reclaim correctly fails closed there; `89dee6e` skips the test off verified local filesystems.

`89dee6e` also adds these results to the Verification Boundary in `docs/mkdir-lock-reference.md`. `README.md` is unchanged.

### Still needed

Run the `strif-3gkl` commands on a Linux machine with the real drive mounted, then record its `FSTYPE`, mount options and counts under `strif-i9v1`.

CI on 89dee6e: 13/13 checks pass. Report posted on PR #24.
