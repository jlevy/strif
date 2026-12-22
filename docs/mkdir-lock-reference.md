# Cross-Platform File Locking and Filesystem Concurrency

This document is the design rationale and wire-format specification for
[`strif.mkdir_locking`](../src/strif/mkdir_locking.py).

- **Part 1: First-Principles Design Rationale and Lock Selection**—how to choose among
  lock-free replacement, host-local kernel locks, `strif.mkdir_lock`, and databases or
  object-store CAS; primary-source evidence on shared-mount failures; a first-principles
  proof of the token-named owner-file design; operational boundaries, performance,
  durability, operator recovery, and the verification boundary.
- **Part 2: `strif` Directory Lock Format and Protocol Specification
  (`mkdir_lock/v1.0`)**—normative layout, path and identifier rules, JSON schema,
  protocol rules, scoped process liveness, ownership, error boundaries, versioning, and
  the public Python API.

This document’s URL
(`https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md`) is stable
from `v4.0.0` on; docstrings and error messages link to it directly.

* * *

# Part 1: First-Principles Design Rationale and Lock Selection

## Choosing the Right Concurrency Mechanism

Match the concurrency mechanism to the workload and mount topology:

1. **Atomic file replacement without a lock:** Stage a sibling file in the destination
   directory and publish with `os.replace()` (`strif.atomic_output_file()` or
   `strif.atomic_write_text()`) when each key has one owner, writes are idempotent, or
   last-writer-wins is valid.
   - **Write-once or generation files:** Commit with a no-replace primitive
     (`renameat2(RENAME_NOREPLACE)` on Linux, `renameatx_np(RENAME_EXCL)` on macOS, or
     `link(2)` then `unlink(temp)` on POSIX/NFS, noting that a crash before `unlink`
     leaves a residual hard link); for lock-free read-modify-write, commit `key/000123`
     and have losers re-read and retry.
   - **Per-writer append logs:** Give each writer its own file and merge on read.
     Never append concurrently from multiple NFS clients with `O_APPEND`: NFS has no
     wire-level append RPC, so Linux `nfs_file_write` (`fs/nfs/file.c`) revalidates
     `i_size` and sends a `WRITE` at that explicit offset, overwriting peer bytes.
   - **Lock-free readers over locked writers:** Pair a writer mutex with an atomically
     replaced seqlock epoch file (`active:<id>` before mutations, `quiescent:<id>`
     before unlock); readers confirm the lock is absent and observe the same
     `quiescent:<id>` before and after reading.
   - **Read-modify-write hygiene:** Treat only `ENOENT` as absent prior state (never
     broad `except` or `Path.exists()`). Retry `ESTALE`/`ENOENT` on NFS readers and
     `EPERM`/`EACCES`/`EBUSY` on Windows writers facing handles opened without
     `FILE_SHARE_DELETE`.
2. **OS kernel advisory locks (`flock` / `F_OFD_SETLK` / `LockFileEx`):** A clean, fast
   choice (~0.03 ms per uncontended cycle versus ~2.5 ms for `mkdir_lock`) with
   automatic kernel release on `SIGKILL` or container restart for **known host-local
   paths** (such as `/run` or private single-host daemon state) when observing four
   hygiene rules:
   1. Lock a **dedicated writable regular file** on a fixed local path—never a renamed
      data file, never `$TMPDIR`, never a network or FUSE mount, and never a path swept
      by `/tmp` cleaners during a hold.
   2. **Never lock a directory file descriptor.**
   3. **Never use `fcntl(F_SETLK)` or `lockf(3)` in a multi-threaded process.**
   4. **Re-verify `fstat(fd) == lstat(path)` after acquiring the lock** (and never probe
      non-blockingly before recursive deletion on mounts where locks may degrade).
3. **Portable directory mutex (`strif.mkdir_lock`):** The right default whenever the
   path may sit on a **shared, user-chosen, or cross-platform mount** (NFSv3/v4, SMB,
   AWS EFS, GCP Filestore, cross-container volumes, workspaces, repositories, or
   `$HOME`) or when you want one zero-dependency, fail-closed, crash-inspectable
   multi-file mutex across Linux, macOS, and Windows without kernel `lockd` wedges.
4. **Transactional database, single-writer daemon, or object-store CAS:** Use a
   single-writer daemon or local SQLite WAL for hot single-host contention; use a server
   transactional database for high-frequency multi-host writes or distributed failover
   needing renewable leases with monotonic **fencing tokens**; use native conditional
   writes (`If-None-Match` on S3, `ifGenerationMatch` on GCS) for object storage and
   object-store FUSE mounts (`gcsfuse`, `s3fs`, `rclone mount`).

### Why Kernel Locks Fail on Shared and User-Chosen Mounts

Tools built for “local” files routinely run against NFS home directories, cloud POSIX
filestores, SMB shares, or container volumes, where kernel locks degrade silently or
wedge:

- **Linux NFS directory fds silently degrade to host-local locks:** `nfs_dir_operations`
  (`fs/nfs/dir.c`) defines neither `.flock` nor `.lock`. `SYSCALL_DEFINE2(flock)`
  (`fs/locks.c`) sees `f_op->flock == NULL` on an `O_RDONLY` directory fd and falls back
  to local VFS locking (`locks_lock_file_wait()`). No RPC reaches the NFS server on
  NFSv3 or NFSv4; two hosts enter the critical section together without error.
- **Linux NFS regular-file traps and mount-option degradation:** Since Linux 2.6.12,
  `nfs_file_operations` (`fs/nfs/file.c`) emulates `flock` with whole-file byte-range
  locks on the server, making `flock` and `fcntl` interact on NFS. On **NFSv4**,
  `nfs4_proc_lock` (`fs/nfs/nfs4proc.c`, commit `55725513`) enforces `FMODE_WRITE` for
  `F_WRLCK` (`-EBADF` on `O_RDONLY`). On **NFSv3**, `nfs3_proc_lock` delegates to
  `nlmclnt_proc` (`fs/lockd/clntproc.c`), where server `nlm_fopen` (`fs/nfsd/lockd.c`)
  checks write permission and maps failures to `-ENOLCK` or `-ESTALE`. Mounting with
  `nolock` or `local_lock=flock`/`all` sets `NFS_MOUNT_LOCAL_FLOCK` and silently makes
  `flock` host-local.
- **NFSv3 NLM (`lockd`/`statd`) dead-client wedges and hangs:** The server’s NLM grace
  period (`fs/lockd/svclock.c`) covers *server* restarts.
  If an NFSv3 *client* crashes without rebooting to send an NSM (`statd`) notification
  (ephemeral container, spot VM, retired host), its NLM locks wedge indefinitely until
  cleared manually; firewalled NLM/statd ports stall blocking locks in uninterruptible
  kernel waits.
- **NFSv4 lease stalls and mid-flight revocation:** NFSv4 server leases
  (`fs/nfs/nfs4state.c`) avoid permanent dead-client orphans, but network partitions or
  state-recovery stalls hang callers or revoke held locks mid-operation, surfacing as
  `EIO`/`EBADF` or admitting an unfenced second writer.
- **Object-store FUSE (`gcsfuse`) silently downgrades locks to host-local:** `gcsfuse`
  mounts via `jacobsa/fuse` (`cmd/mount.go`, `connection.go`) without `FUSE_FLOCK_LOCKS`
  or `FUSE_POSIX_LOCKS`. Linux `fs/fuse/inode.c` sets `fc->no_lock = 1` and
  `fc->no_flock = 1`, servicing locks purely inside the local VFS.
- **POSIX `fcntl(F_SETLK)` and `lockf(3)` break across threads:** Two threads or
  `open()` calls in one process do not exclude each other, and `close()` on *any* fd to
  that inode drops **all** POSIX locks held by the process (`fs/locks.c`). `F_OFD_SETLK`
  (POSIX.1-2024) fixes process-scoping on Linux, macOS, and illumos, but is unavailable
  on Windows and the BSDs and retains kernel locks’ network and unlink hazards.
- **Local unlink races and Windows sharing violations:** Unlinking a lock file during a
  hold admits a second holder on a new inode (`fstat == lstat` protects only waiters
  that opened the file beforehand), and `$TMPDIR` diverges across macOS `/var/folders`,
  systemd `PrivateTmp`, and containers.
  On Windows and SMB, mandatory `LockFileEx` locking and default handles lacking
  `FILE_SHARE_DELETE` trigger `EPERM`/`EACCES`/`EBUSY`.

### Comparison with Alternative Locking Mechanisms

| Mechanism | Primitive & Scope | Local & Mount Support | Pause / `SIGSTOP` Safety | Crash Recovery | Key Tradeoffs |
| --- | --- | --- | --- | --- | --- |
| **`strif.mkdir_lock`** (`mkdir_lock/v1.0`) | Staged `rename` of `<lock>/owner-<token>.json`; multi-file mutex | Local POSIX/Win (~2.5 ms), FAT/exFAT, SMB, default-option NFSv3/v4 (live mount CI pending) | Fail-closed (scoped local dead-PID only, or `reclaim_dead=False`) | ABA-free local dead-owner & reboot reclaim; token-bound operator release otherwise | Zero deps, zero unlocked clutter, `LockLostError`, cross-language spec; sync-only, non-reentrant, no sticky `/tmp` multi-user |
| **`filelock.FileLock`** (`flock` / `LockFileEx`) | OS kernel advisory/byte-range lock; multi-file mutex | Local POSIX/Win (~0.03 ms), SMB (mandatory byte lock); unsafe/host-local on NFS & FUSE | Held locally; NFSv4 leases can revoke on partition | Instant kernel release on `SIGKILL`/restart (except NFSv3 NLM orphan) | Fastest locally, reentrant, async, sticky-`/tmp` hardened; degrades silently on NFS dir fd / `nolock` |
| **`filelock.SoftFileLock`** (v4.x) | `O_CREAT \| O_EXCL` PID/start-token marker + `RENAME_EXCHANGE` takeover | Local POSIX/Win; create works on NFS/SMB but stale break disabled there | Safe unless deprecated `lifetime=` is set | Local dead-PID reclaim via `renameat2`/`renamex_np` (no `machine_id`, no zombie check, no NFS/SMB break) | Reentrant, async, sticky-`/tmp` hardened; 0-byte `SIGKILL` wedge, POSIX release `lstat`→`unlink` race |
| **`filelock.StrictSoftFileLock`** (v4.x) | Sentinel + `.filelock/claims/` Lamport doorway via `os.link` (Win: `FileRenameInfo`) | Local NTFS/POSIX & NFSv3/v4 (`noac,lookupcache=none` required); fails on SMB, FAT/exFAT | Strict fail-closed (never auto-evicts) | Manual `force_break(claim_name)` only (even after local `SIGKILL`) | ABA-free, async, NFS-CI-verified; ~30+ syscalls, permanent clutter, no `LockLostError`, requires hard links |
| **`filelock.SoftFileLease`** (v4.x) | Marker + daemon `utime` heartbeat + monotonic expiry (`on_compromise`) | Local POSIX/Win; expiry takeover disabled on NFS/SMB (needs `RENAME_EXCHANGE`) | Evicts paused live holders without fencing token | Automatic after `lease_duration` on local FS; local dead-PID reclaim | Live `on_compromise` callback & clock-skew immunity; not a mutex (no fencing), no NFS/SMB expiry |
| **`flufl.lock`** (v10.0) | `link(2)` claim file + client-clock `utime` lease; multi-file mutex | Local POSIX & NFS; fails without hard links (FAT/exFAT, SMB/FUSE); Win `WinError 32` unlink traps | Evicts paused live holders; `_break()`/`unlock()` ABA can delete a live successor | Automatic after client-clock lease timeout (requires NTP; DST `mktime` hazard) | `psutil`/`atpublic` deps; not fork-safe; lost NFSv3 `LINK` reply raises `AlreadyLockedError` |
| **`proper-lockfile`** (Node v4.1) | Empty `mkdir` dir + `utimes` heartbeat (`mtime` as owner cookie) | Local POSIX/Win, SMB; mixes server/client clocks on NFS with zero `ESTALE` handling | Evicts paused live holders; stale `rmdir` & unguarded `unlock`/`onExit` delete successors | Automatic after `stale` age (`>= 2 s`); no PID/host metadata | Simple Node API; empty dir cannot prevent stale-`rmdir` ABA or clock-skew theft |
| **Git `.lock`** (`lockfile.c`) | `O_CREAT \| O_EXCL` `<target>.lock` committed by `rename`; single file | Local POSIX/Win, NFSv3+/SMB; lost `CREATE` reply strands `.lock` | Strict fail-closed | `atexit`/signal cleanup only; optional `~pid.lock` hint (`core.lockfilePid`), zero `SIGKILL` reclaim | Simple atomic single-file commit; `lockfile.c` globals are single-threaded |
| **SQLite WAL** (or `filelock.ReadWriteLock`) | Local ACID DB / SQLite RW transactions | Fast local POSIX/Win only; corrupts/stalls mutable DBs on NFS/SMB | Transactional | Automatic local recovery | Supports RW locks & structured state; strictly host-local |
| **Server DB / Object-Store CAS** | Server ACID, `If-None-Match` / `ifGenerationMatch`, or fenced RW log (`filelock.SoftReadWriteLock` on NFS) | FS-independent; required for `gcsfuse`/`s3fs` and multi-host failover | Safe with monotonic fencing tokens | Server transactions or fenced lease eviction | Required for object-store FUSE and cross-host failover; heavier operational footprint |

*(Verified firsthand against `tox-dev/filelock` v4.7.0 `4e5a605`, `flufl.lock` 10.0.0
`12d06149`, `node-proper-lockfile` v4.1.2 `9f8c303c`, and Git `lockfile.c` `dec13ab6`.)*

Prefer `tox-dev/filelock` v4.x when you need host-local kernel speed, `asyncio`
integration, reader-writer locks (including `SoftReadWriteLock` with monotonic fencing
on NFS/EFS), or untrusted multi-user sticky-`/tmp` co-tenancy.
Prefer `strif.mkdir_lock` when you want one zero-dependency primitive across local
POSIX/Windows, SMB, FAT/exFAT, and default-option NFSv3/v4 that combines fail-closed
ABA-free exclusion, automatic local dead-owner and reboot recovery, `LockLostError`, and
zero unlocked clutter.

* * *

## First-Principles Derivation: Token-Named Owner Files

Directory `rename(2)` and `rmdir(2)` are server-atomic across Linux, macOS, Windows NTFS
(`MoveFileExW` without replace), SMB, and NFSv3/v4, require no `link(2)`, and exclude
threads in one process.
Two missing OS primitives determine the `mkdir_lock/v1.0` design:

### 1. Born Non-Empty via Staged Directory Rename

No OS provides atomic `create_dir_with_file(path, owner_file)`. A bare
`mkdir(lock_path)` followed by writing an owner file opens an empty-directory window
where readers cannot distinguish initialization from cleanup, and POSIX
`rename(non_empty_dir, empty_dir)` silently overwrites an empty directory.
Staging `.<name>.locktmp/stage-<token>/owner-<token>.json` and publishing via one atomic
`os.rename(stage_dir, lock_path)` ensures every lock is born **non-empty** with complete
owner metadata. Renaming onto a *non-empty* directory fails atomically (`ENOTEMPTY` or
`EEXIST` on POSIX; `EEXIST`/`PermissionError` on Windows/SMB), preventing any contender
from overwriting a held lock.

### 2. Why Moving `<lock>/owner-<token>.json` Beats Directory-Rename Release

No OS provides atomic `rename_if_inode_equals` or `rmdir_if_inode_equals`. Protocols
that release or reclaim by renaming `<lock>` itself suffer from the **ABA race**: Actor
1 inspects holder `A` and pauses (GC, laptop sleep, stale NFS `acdirmin`/`acdirmax`
dentry cache, or Windows path alias); Actor 2 releases `A` and successor `B` acquires
`<lock>`; Actor 1 resumes and renames `B`’s live `<lock>` out of the way, admitting a
second holder. Blocking that race under directory-rename release requires deterministic
tombstone directories, hazard-pointer guard files, guard-owner liveness checks, and
300-second post-release clutter.

`mkdir_lock/v1.0` eliminates ABA **by construction** by **never renaming `<lock>` on
release or dead-owner reclaim**. Every retirement moves **only** the token-named owner
file out of `<lock>`, removes `<lock>` if empty, and deletes the receipt:

```text
1. os.rename(<lock>/owner-<token>.json, .<name>.locktmp/retire-<attempt_id>.json)
2. close(lock_fd); os.rmdir(<lock>)              # ignores ENOTEMPTY / EEXIST / ENOENT
3. os.unlink(.<name>.locktmp/retire-<attempt_id>.json)
4. close(locktmp_fd); os.rmdir(.<name>.locktmp)  # ignores ENOTEMPTY / ENOENT
```

Every concurrent race resolves safely in one server-atomic step:

- **Delayed actor versus successor `B`:** Actor 1’s rename names `owner-A.json`
  explicitly. Even under arbitrarily stale NFS dentry caches or Windows path aliases,
  `<lock>` now holds `owner-B.json`, so the server returns `ENOENT` or `ESTALE` and
  leaves `B` untouched.
- **Delayed `os.rmdir(<lock>)`:** If Actor 1 moves `owner-A.json` out and pauses before
  `os.rmdir(<lock>)` while `B` acquires `<lock>` (replacing the empty directory or
  creating a new one with `owner-B.json`), Actor 1’s delayed `os.rmdir(<lock>)`
  atomically fails with `ENOTEMPTY`/`EEXIST` because `B`’s directory is non-empty.
- **Zero tombstones or hazard guards:** No deterministic tombstone directory,
  hazard-pointer guard file, guard liveness scan, or 300-second post-release directory
  clutter is required.

Step 1 **renames** `owner-<token>.json` into `.<name>.locktmp/retire-<attempt_id>.json`
rather than calling `os.unlink()` in place for two reasons:

1. **NFS `.nfsXXXX` silly-rename immunity:** Unlinking an open file on NFSv3/v4 (such as
   `owner-<token>.json` while a waiter inspects it) triggers a client “silly-rename” to
   `.nfsXXXX` *inside the same directory*. Inside `<lock>`, a `.nfsXXXX` file keeps
   `<lock>` non-empty and stalls contenders.
   Moving the file out via `rename` never silly-renames inside `<lock>`; any `.nfsXXXX`
   from unlinking `retire-<attempt_id>.json` lands harmlessly inside `.<name>.locktmp/`,
   ignored by strict sidecar regexes and removed once the reader closes its fd.
2. **Exact per-caller lost-reply receipt (NFSv3 / NFSv4.0 `RENAME`):** Because each
   retirement uses a unique `attempt_id`, if the server commits step 1 and its reply is
   lost, the caller’s retry gets `ENOENT` and finds its own `retire-<attempt_id>.json`
   with matching `token`. Exactly one caller—the winner—returns `True`; concurrent
   operators or reclaimers with other `attempt_id` values return `False`.

### Ephemeral `.<name>.locktmp/` and Empty-Directory Tradeoff

Keeping all transient sidecars inside `<parent>/.<name>.locktmp/` (removed via `rmdir`
whenever empty) leaves zero steady-state clutter in `<parent>`, limits sidecar scans to
`O(1)` entries rather than scanning `<parent>`, converges automatically to one inode on
case-insensitive APFS/NTFS volumes, adds only 9 bytes of filename overhead, and sorts
chronologically via UTC-timestamped base36 IDs (see Part 2 for exact grammar and
limits).

Because retirement empties `<lock>` before `os.rmdir(<lock>)`, an **empty** directory at
`<lock>` is an explicit unlocked or in-transition state.
On POSIX, the next acquirer’s `os.rename(stage_dir, lock_path)` atomically replaces an
empty `<lock>` directory; on Windows NTFS and Linux/macOS SMB mounts (where renaming
onto an existing empty directory fails), an acquirer observing `"empty"` verifies it is
not a symlink or reparse point, calls `os.rmdir(<lock>)`, and retries `rename`.
Non-empty unrelated directories remain strictly protected (`ENOTEMPTY` /
`"unexpected"`). Consequently, `mkdir_lock` must never share `lock_path` with
bare-`mkdir` callers: migrating an existing lock path requires a **non-rolling cutover**
(stop all old-protocol callers and clear leftover files before the first `mkdir_lock`
caller runs).

* * *

## Semantics, Boundaries, and Intentional Omissions

### Fail-Closed Local Scope and Intentional Omissions in `v1.0`

- **Local-scope dead-owner recovery:** With `reclaim_dead=True` (default), automatic
  reclaim applies only to holders proven dead on **this machine** (`host` and
  `machine_id`) in **this PID namespace** (in this boot, or on macOS and Linux’s initial
  PID namespace `pid:[4026531836]` in an earlier boot; see
  [Rule 6](#6-scoped-process-liveness)). Locks stranded by a container restart, a host
  reboot under a container or WSL2, a reboot without a readable machine ID, or a remote
  host crash remain held until an operator releases them by token—the same fail-closed
  end state as an NLM dead-client wedge, but visibly inspectable and cleared in one
  call.
- **Intentional omissions in `v1.0` (no `instance_id`, no timed leases):** `v1.0` omits
  ambient or override instance IDs (`STRIF_LOCK_INSTANCE_ID` / `instance_id`) and
  age-based expiry. Any override ID duplicated across replicas, shared during rolling
  updates, or inherited by a child entering a new PID namespace (sandbox, nested
  container, `unshare`) silently authorizes live-lock theft.
  Even strict-looking scheduler settings—such as Kubernetes `CronJob` with
  `concurrencyPolicy: Forbid` and `podReplacementPolicy: Failed`—allow overlap in
  upstream controller edge cases (manual runs, missed status sync, force-deleted pods),
  so deployment exclusivity cannot be safely assumed inside a filesystem library.
  Because `mkdir_lock/v1.x` ignores unknown JSON keys, an explicit-only extension
  remains possible in a future `v1.x` minor release if a genuinely fenced runtime needs
  it.
- **Unique machine IDs:** Liveness assumes `(host, machine_id)` uniquely identifies one
  machine sharing the mount (and on Windows, that processes sharing `MachineGuid` are
  visible to `OpenProcess`). Cloned VMs or images with baked `/etc/machine-id` or
  missing Windows `sysprep`, `--pid=host` containers reading image `/etc/machine-id`,
  and snapshot-cloned microVMs/CRIU restores must regenerate machine IDs on first boot
  or pass `reclaim_dead=False`.
- **Containers and WSL2:** Non-initial Linux PID namespace numbers are recycled across
  boots, so Linux earlier-boot proof is restricted to `pid:[4026531836]`. On WSL2, the
  host is the WSL utility VM (`vmIdleTimeout` / `wsl --shutdown`), and idle
  distributions stop after `instanceIdleTimeout` and restart in a new PID namespace;
  dead holders are reclaimed only while the distribution stays running.
  Windows containers are untested; pass `reclaim_dead=False` unless co-located
  containers see each other’s PIDs.
- **`reclaim_dead=False`:** Disables all liveness inference and dead-owner retirement
  (Git-style operator-only mode); expired sidecars in `.<name>.locktmp/` are still
  pruned strictly by age.

### Operational Boundaries

- **Same-user or shared-group participants:** All callers sharing a lock must run as the
  same user, or share a group with `umask 002` on a setgid, non-sticky parent directory
  (or an equivalent POSIX/NFSv4 ACL). Sticky directories (`/tmp`, `/run/lock`,
  `/dev/shm`) cannot host cross-user locks because non-owners cannot rename onto or
  `rmdir` another user’s directory.
  Outside this precondition the protocol fails closed (including fail-fast
  `PermissionError` when `.<name>.locktmp/` would shut out another user’s holder, and
  sticky-parent refusal on dead-owner reclaim); one edge case remains if a
  different-user contender is killed between creating and removing its own
  `.<name>.locktmp/`, leaving a directory the holder cannot write into until removed.
- **Co-tenant metadata visibility:** `owner-<token>.json` is created with mode `0o664`
  (umask-masked), readable by anyone who can traverse `<parent>` (`host`, `pid`,
  `boot_id`, namespaces, and keyed `machine_id` hash—never the raw machine ID). Restrict
  `<parent>` permissions (`0700` or `2770`) where that disclosure is unacceptable.
- **Not for object-store FUSE (`gcsfuse`, `s3fs`, `rclone mount`):** Verified against
  `GoogleCloudPlatform/gcsfuse` and `jacobsa/fuse`: `flock`/`fcntl` are silently
  host-local (`no_flock=1`, `no_lock=1`), `link(2)` returns `ENOSYS`, `rmdir` is
  non-atomic, stat/type caches default on (60 s TTL, 5 s negative cache), directory
  `mtime` is untracked, flat-bucket directory rename is disabled, hierarchical rename
  onto an empty target uses a non-atomic two-step `DeleteChildDir` then `RenameFolder`,
  and cross-mount flushes return `ESTALE`.
- **SQLite on NFS and SMB:** Keep mutable SQLite databases on local storage.
  Per the SQLite URI spec, `file:<path>?mode=ro&immutable=1` disables all locking and
  change detection and is safe **only** on strictly write-once snapshot files.
- **Timed leases are not mutexes:** Unfenced age-based expiry admits two live holders
  after pauses or partitions; pair timed leases with monotonic **fencing tokens**
  enforced by the storage target.
- **Parent directories and process ownership:** `<parent>` must exist unless
  `make_parents=True`. Locks are non-reentrant and belong strictly to the acquiring
  process ([Rule 7](#7-process-thread-fork-and-signal-ownership)).

### Performance, Durability, and Timeouts

- **Measured cost:** On a local external macOS filesystem with `fsync=False`, a full
  uncontended acquire-and-release cycle takes ~2.5 ms at the median, versus ~0.03 ms for
  local `flock(2)` (staging, JSON serialization, `rename`, `rmdir`, and platform
  identity lookups). Enabling `fsync=True` adds file and directory flush latency (one to
  tens of milliseconds depending on media and cache policy).
  On network mounts, metadata calls are server round trips; prefer coarse critical
  sections and `poll_interval` of 0.25–1.0 s.
- **Durability (`fsync: bool = False` default):** Matching `strif.atomic_write_text()`,
  `fsync` defaults to `False` so normal acquisitions and `timeout=0` try-locks avoid
  disk flushes. Pass `fsync=True` when post-power-loss reboot recovery on
  delayed-allocation filesystems is needed ([Rule 3](#3-acquire)). Caveat on macOS:
  `fsync()` passes data to the drive without flushing its volatile write cache; only
  `fcntl(F_FULLFSYNC)` orders across power loss, at tens of milliseconds per call, which
  `strif` does not invoke (matching SQLite’s default `fullfsync=OFF`). A zero-length
  `owner-<token>.json` left in `<lock>` by power loss fails closed as `"unexpected"`;
  zero-length sidecars in `.<name>.locktmp/` are pruned after `retention_s`. Releases
  are not flushed.
- **Timeout semantics:** `timeout` must be finite and non-negative.
  It bounds the **contention retry loop**, never a single blocked kernel or unresponsive
  NFS/SMB syscall (such as a hard-mounted NFS server outage in uninterruptible sleep).
  `timeout=0` makes one attempt (plus at most one post-deadline retry after clearing an
  unlocked empty `<lock>` or retiring a dead holder).
  Size `timeout` to longest critical section times peak waiters plus margin (0 for
  try-locks, a few seconds for interactive CLIs, 30 s default for short updates, minutes
  for batch work); there is no queue or fairness.
- **Branching on `LockTimeoutError.holder_state`:** Surface `str(exc)` (names host, PID,
  token, and—except when `"running"`—the release call) and branch on `exc.holder_state`:
  - `"running"` or `"contended"`: lock is busy; retry with backoff or a longer timeout.
  - `"unknown"`: holder could not be proven dead (remote host, other
    container/namespace, or unverified local PID); retry within busy budget, then
    escalate.
  - `"dead"`: holder proven dead but not reclaimed (`reclaim_dead=False`, timeout
    reached first, or permission denial); retry once if `reclaim_dead=True` timed out
    mid-reclaim, else escalate without blindly enabling `reclaim_dead` on cloned-machine
    deployments.
  - `"invalid"`: corrupt or foreign content; escalate
    ([Operator Recovery](#operator-recovery), step 2).

* * *

## Operator Recovery

When automatic reclaim does not apply, `LockTimeoutError` (`holder_token`) and
`ls <lock_path>/` (which displays `owner-<token>.json` directly) identify the holder:

1. **Valid record, holder gone:** Confirm out of band that `host` and `pid` in
   `owner-<token>.json` have exited, then call
   `release_mkdir_lock(lock_path, token="<checked token>")`. Always pass the token of
   the holder you verified—never a token re-read at release time (a fresh read can name
   a new live successor).
   Stale or duplicate calls return `False` harmlessly.
   **Never `rm -r` `<lock_path>`**: deleting `owner-<token>.json` in place exposes an
   empty directory or deletes a successor’s lock.
2. **Unexpected content (`holder_state == "invalid"`):** No API bypass exists by design.
   Stop every caller using `lock_path`, then remove `<lock_path>/` and
   `.<name>.locktmp/`.
3. **Failed acquisition after possible commit:** If `acquire_mkdir_lock()` raises after
   a commit attempt and bounded rollback fails, it logs a warning and attaches an
   exception note (`__notes__`) with `token` and the `release_mkdir_lock(...)` call;
   local contenders with `reclaim_dead=True` can also reclaim it once that process
   exits.

* * *

## Verification Boundary

- **Live-executed in CI and local runs:** Linux (ext4, Python 3.11–3.15), macOS (APFS,
  including `clang` ABI verification of `struct proc_bsdinfo`), and Windows (NTFS).
  [`tests/test_mkdir_locking.py`](../tests/test_mkdir_locking.py) runs multi-thread and
  multi-process counter oracles, real dead-owner reclaim, real Linux PID and time
  namespaces via `unshare` (`STRIF_REQUIRE_NAMESPACE_TESTS=1` in CI), independent
  machine-ID cross-checks (`/etc/machine-id`, `ioreg`, `reg query`), fork-into-new-PID-1
  ownership checks, and deterministic fault-injection replays (lost NFSv3 `RENAME`,
  `ESTALE`, `.locktmp` vanish races, empty-`<lock>` races, SMB `EACCES`/`EBUSY`, NFS
  close-time flush errors, post-commit interrupts).
  Cross-user sticky/setgid/world-writable tests run locally with two UIDs in a private
  mount namespace.
- **Outstanding live validation:** **Live multi-client NFSv3, NFSv4, and SMB mount
  validation remains outstanding** (tracked in `strif-3gkl`). Network-mount error
  handling—including Windows-semantics SMB `STATUS_ACCESS_DENIED` (`EACCES`) on
  contended directory rename, Samba refusing to rename a directory with an open file
  below it, and NFSv4 cached negative lookups between release and re-acquisition—comes
  from Linux kernel, Samba, and RFC primary sources and is exercised via fault injection
  until live loopback NFSv3/v4.2 and CIFS runs complete.

* * *

## Primary-Source References

- **Linux kernel (`torvalds/linux`) and RFCs:** `fs/locks.c`, `fs/nfs/dir.c`,
  `fs/nfs/file.c`, `fs/nfs/nfs3proc.c`, `fs/nfs/nfs4proc.c` (commit
  [`55725513`](https://github.com/torvalds/linux/commit/55725513b5ef9d462aa3e18527658a0362aaae83)),
  `fs/nfs/nfs4state.c`, `fs/lockd/{clntproc,svclock,svcsubs}.c`, `fs/nfsd/lockd.c`,
  `fs/fuse/{inode,file}.c`, `include/linux/proc_ns.h` (`PROC_PID_INIT_INO`),
  `include/uapi/linux/nsfs.h` (`PID_NS_INIT_INO`, `0xEFFFFFFC`),
  [RFC 1813 (NFSv3 §3.3.14, §4.5)](https://www.rfc-editor.org/rfc/rfc1813),
  [RFC 7530 (NFSv4 §16.27)](https://www.rfc-editor.org/rfc/rfc7530),
  [`flock(2)`](https://man7.org/linux/man-pages/man2/flock.2.html),
  [`nfs(5)`](https://man7.org/linux/man-pages/man5/nfs.5.html).
- **Git lockfiles (`git/git`):**
  [`lockfile.h`](https://github.com/git/git/blob/master/lockfile.h),
  [`lockfile.c`](https://github.com/git/git/blob/master/lockfile.c),
  [`tempfile.c`](https://github.com/git/git/blob/master/tempfile.c).
- **Runtimes, FUSE, and storage:** [`python/cpython`](https://github.com/python/cpython)
  (`Modules/posixmodule.c` Windows `os.kill(pid, 0)` mapping to `CTRL_C_EVENT`;
  `Doc/library/os.rst` `os.fsync()` calling `_commit()`), Microsoft UCRT
  `lowio/commit.cpp` (`_commit()` maps failed `FlushFileBuffers` to `EBADF`),
  [`GoogleCloudPlatform/gcsfuse`](https://github.com/GoogleCloudPlatform/gcsfuse)
  (`docs/semantics.md`, `cmd/mount.go`, `internal/fs/fs.go`),
  [`jacobsa/fuse`](https://github.com/jacobsa/fuse) (`connection.go`),
  [SQLite URI (`immutable=1`)](https://www.sqlite.org/uri.html),
  [`Stebalien/tempfile`](https://github.com/Stebalien/tempfile) (`persist_noclobber`).

* * *

# Part 2: `strif` Directory Lock Format and Protocol Specification (`mkdir_lock/v1.0`)

This section is the normative specification for `mkdir_lock/v1.0`
(`LOCK_FORMAT_VERSION = "mkdir_lock/v1.0"`). Conforming implementations in any language
interoperate safely on shared lock directories.

## On-Disk Layout and `.gitignore`

For a lock at `<parent>/<name>`:

- **`<parent>/<name>/`:** The mutex directory.
  While held, contains **exactly one** regular file:
  `<parent>/<name>/owner-<token>.json` (`LOCK_OWNER_FILE_PREFIX = "owner-"`), created
  with mode `0o664` (umask-masked) so shared-group reclaimers under `umask 002` can
  refresh timestamps before retirement.
  An **empty** `<parent>/<name>/` directory is an explicit unlocked or in-transition
  state.
- **`<parent>/.<name>.locktmp/`:** Ephemeral administration directory on the same mount,
  created on demand with mode `0o775` (umask-masked, never `0o777` under `umask 000`)
  and removed via atomic `os.rmdir()` whenever empty.
  Contains **only three** protocol entry types:
  - **`stage-<token>/owner-<token>.json`:** Pre-populated staging directory (mode
    `0o775`, umask-masked) before atomic 1-syscall `os.rename(stage_dir, lock_path)`.
  - **`retire-<attempt_id>.json`:** Per-attempt retirement receipt moved atomically out
    of `<parent>/<name>/`, then unlinked immediately; crash leftovers are pruned after
    `retention_s`.
  - **`clean-<id>/`:** Used **only** by third-party pruning of expired `stage-<token>/`
    directories (detach-first rename before unlinking `owner-<token>.json` so a paused
    acquirer can never publish an emptied `stage-<token>/` into `<lock>`). Never created
    on normal acquire or release.

In steady state, unlocked `<parent>` has neither `<name>/` nor `.<name>.locktmp/`, and
uncontended held `<parent>` has only `<name>/owner-<token>.json`. Name lock paths
`*.lock` and ignore both in `.gitignore`:

```gitignore
# strif mkdir_lock lock directories and ephemeral admin directories
*.lock/
.*.locktmp/
```

For crash triage, `ls <lock>/` shows `owner-<token>.json` directly and
`ls -la .*.locktmp/` sorts abandoned sidecars chronologically.

## Identifier Grammar, Lock Path, and Name Validation

### Tokens and Sidecar IDs

Every `<token>`, `<attempt_id>`, and `<id>` uses `strif`’s UTC-timestamped base36 UID
with 96 bits of cryptographic entropy:

```text
<YYYYMMDD>T<HHMMSS>Z-<ffffff>-<base36>
```

- **Normative regex:** `^[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-z]{1,24}$` (fixed UTC
  timestamp with 6-digit microseconds plus 1–19 generated lowercase base36 chars;
  lowercase alphanumeric outside `T` and `Z`, safe on case-insensitive APFS/NTFS;
  matches up to `48` bytes while generated 96-bit tokens are `<= 43` bytes, so every
  internal filename `retire-<id>.json` stays `<= 60` bytes).
- **Recognized filenames:** `^owner-(<TOKEN>)\.json$` inside `<lock>/` or
  `stage-<token>/`; `^stage-(<TOKEN>)$`, `^retire-(<TOKEN>)\.json$`, and
  `^clean-(<TOKEN>)$` inside `.<name>.locktmp/`. Any other entry in `.<name>.locktmp/`
  (including NFS `.nfs*` files) is foreign and MUST NOT be touched.

### Bounded Text, Path Anchoring, and Name Validation

A valid **text** string has at most 255 Unicode code points and none of: U+0000–U+001F,
U+007F–U+009F, U+D800–U+DFFF, U+061C, U+200E, U+200F, U+2028, U+2029, U+202A–U+202E, or
U+2066–U+2069 (controls, surrogates, line/paragraph separators, and bidirectional
controls).

Acquisition and release MUST reject syntactically invalid paths with `ValueError` before
any filesystem call, while names exceeding the filesystem’s `NAME_MAX - 9` limit MUST
fail with `ENAMETOOLONG` (`OSError`):

1. Reject empty paths and raw trailing `.` or `..` components before normalization.
2. Anchor relative paths against `os.getcwd()` at call time without resolving a final
   symlink, so later `chdir()` cannot strand release and a symlink at `lock_path` raises
   `NotADirectoryError`.
3. Validate `<name>` (`lock_name`):
   - Non-empty valid **text**, not `.` or `..`, containing no `/` or `\`.
   - **No trailing `.` or `' '` (ASCII space):** Rejected cross-platform to prevent
     POSIX/Win32/SMB alias divergence.
   - **No Windows DOS reserved device names:** Reject `CON`, `PRN`, `AUX`, `NUL`,
     `COM1`–`COM9`, and `LPT1`–`LPT9` (case-insensitive), bare or followed by optional
     ASCII spaces before the first `.` (such as `nul.lock` or `CON .lock`), enforced
     cross-platform.
   - **No reserved admin-directory names:** Reject names starting with `.` and ending
     with `.locktmp` under ASCII case folding plus U+212A KELVIN SIGN (`\u212a` → `k`).
   - **Length limit (filesystem check):** UTF-8 byte length MUST fit the target
     filesystem’s `NAME_MAX - 9` (246 bytes on `NAME_MAX = 255`; 134 bytes on eCryptfs
     `143`), failing with `ENAMETOOLONG` (`OSError`) otherwise.

## Owner Record JSON Schema (`owner-<token>.json`)

`owner-<token>.json` is the sole JSON record type in `mkdir_lock/v1.0` (UTF-8 JSON
object, at most **64 KiB** / 65,536 bytes):

```json
{
  "format": "mkdir_lock/v1.0",
  "lock_name": "index.lock",
  "token": "20261219T143012Z-481920-k8f2x9q1m0v7c3b5p4n",
  "owner": {
    "host": "worker-01.example",
    "pid": 12345,
    "machine_id": "5a9a182042c56695cf713a69f79b8cd2",
    "boot_id": "550e8400-e29b-41d4-a716-446655440000",
    "pidns": "pid:[4026531836]",
    "timens": "time:[4026531834]",
    "start_ticks": 987654,
    "create_time": 1766154600.125
  }
}
```

### Top-Level and `owner` Fields

Top-level required keys: `format` (`"mkdir_lock/v1.0"`; see
[Format Versioning and Compatibility](#format-versioning-and-compatibility)),
`lock_name` (valid lock name matching `lock_path.name`, or an `lstat`-verified
same-inode alias on case-insensitive or Unicode-normalizing volumes), `token` (valid
token; MUST equal `<token>` in `owner-<token>.json`), and `owner` (JSON object).

| `owner` Field | Requirement | Type and Semantics |
| --- | --- | --- |
| `host` | Required | Non-empty **text**: `uname().nodename` on POSIX, computer name on Windows. Generic names (`localhost`, `localhost.localdomain`, `localhost6`, `localhost6.localdomain6`, `(none)`, case-insensitive) never qualify for [Rule 6.2](#6-scoped-process-liveness). If the OS returns an empty or text-invalid node name, writers emit `"(none)"` and readers whose own node name is empty or invalid never match local scope. |
| `pid` | Required | Positive integer (`int` in `[1, 2**32 - 1]`, bools excluded): `getpid()`. |
| `machine_id` | Optional nullable | Non-empty **text** or `null`: keyed HMAC-SHA256 hash of the platform machine identifier (below). |
| `boot_id` | Optional nullable | Non-empty **text** or `null`: Linux authentic `/proc/sys/kernel/random/boot_id` (UUID, rejected if bind-mounted; see [Rule 6](#6-scoped-process-liveness)); macOS `sysctl kern.bootsessionuuid` (UUID) or `boot:<kern.boottime seconds>`; Windows `boot:<int(now - GetTickCount64() / 1000)>` (diagnostic only). |
| `pidns` | Optional nullable | Non-empty **text** or `null`: Linux `readlink("/proc/self/ns/pid")` when `/proc` belongs to the writer’s PID namespace (below); `null` elsewhere. |
| `timens` | Optional nullable | Non-empty **text** or `null`: Linux `readlink("/proc/thread-self/ns/time")` (falling back to `/proc/self/ns/time` on `ENOENT`); `null` elsewhere. |
| `start_ticks` | Optional nullable | `int >= 0` (bools excluded) or `null`: Linux field 22 (`starttime`) of `/proc/<pid>/stat` in the writer’s time namespace. |
| `create_time` | Optional nullable | Finite number `> 0` (bools excluded) or `null`: start time in Unix seconds (Linux `btime + start_ticks / CLK_TCK`; macOS `proc_pidinfo(PROC_PIDTBSDINFO)`; Windows `GetProcessTimes`). |

Python writers emit all eight `owner` keys explicitly (`null` when inapplicable).
Readers MUST treat omitted optional nullable keys as `null`/`None` while strictly
validating type and format whenever present and non-null.
Writers MUST emit `null` for `create_time` or `start_ticks` unless computed accurately
(within 1 s for `create_time`). `v1.0` defines no `instance_id` key.

**Exact kernel `boot_id` UUIDs:** On Linux and macOS, an exact kernel `boot_id` matches
`^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$`
(**case-insensitive**). Readers MUST normalize both sides with `.lower()` before
comparing. `boot:<seconds>` and non-UUID strings are never exact.

**`machine_id` derivation (normative):** Strip surrounding whitespace from the platform
identifier bytes and take the first 32 lowercase hex digits of
`HMAC-SHA256(key=identifier_bytes, msg=b"strif.mkdir_lock/v1.0 machine_id")`:

- **Linux:** `/etc/machine-id`, else `/var/lib/dbus/machine-id` (32 lowercase hex
  digits, not all zeros).
- **macOS:** Hardware UUID (`gethostuuid()`) as an uppercase hyphenated UUID.
- **Windows:** `MachineGuid` under `HKLM\SOFTWARE\Microsoft\Cryptography` (64-bit view,
  UTF-8).
- **Test vectors:** `0123456789abcdef0123456789abcdef` →
  `5a9a182042c56695cf713a69f79b8cd2`; `B5C3A1E2-7F4D-4E21-9A6B-3C8D2E1F0A9B` →
  `fd8f00f2013789e0b3f44fe997729a41`. (Intentionally distinct from
  `systemd-id128 --app-specific`, which keys on 16 decoded bytes and sets UUID version
  bits.)

**Linux `/proc` own-PID-namespace check:** `/proc` matches the process’s PID namespace
only when `NStgid:` in `/proc/self/status` (split strictly on `"\n"` so embedded `\r` or
Unicode line separators in task names cannot forge fields) lists exactly one PID equal
to `getpid()` (falling back to `readlink("/proc/self") == str(getpid())`). Otherwise
writers record `pidns`, `start_ticks`, and `create_time` as `null` and readers treat
owners as `"unknown"`.

* * *

## Normative Protocol Rules

### 1. `.<name>.locktmp/` Lifecycle

- Create `<parent>/.<name>.locktmp` as a real directory on demand with mode `0o775`
  (umask-masked, never `0o777` under `umask 000`); if it is a symlink, NTFS
  junction/reparse point, or non-directory, raise `NotADirectoryError`.
- Creating entries inside `.<name>.locktmp/` retries `ENOENT`, `EINVAL` (macOS APFS
  unlinked-parent window), `ESTALE` (NFS), and Windows transient `PermissionError`
  (`STATUS_DELETE_PENDING`) up to `_LOCKTMP_RACE_RETRIES` (64) times with brief backoff.
- Every exit path verifies `.<name>.locktmp/` is a real directory and tries
  `os.rmdir()`, suppressing `ENOTEMPTY` and `ENOENT`.

### 2. Lock Path Inspection

Inspection classifies `lock_path` into `"absent"`, `"not_a_dir"`, `"empty"`, `"valid"`,
or `"unexpected"`:

1. **Pinned non-following open:** On POSIX, open `lock_path` with
   `O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC` (refusing symlinks
   across `ELOOP`, `EMLINK` on FreeBSD, and `EFTYPE` on NetBSD), verify
   `fstat(dir_fd).st_nlink > 0`, and confirm live `lstat(lock_path)` matches
   `(dev, ino)` and is not a symlink.
   On Windows, check `lstat(lock_path)` and refuse symlinks, junctions, and reparse
   points (`S_ISLNK`, `st_reparse_tag`, `FILE_ATTRIBUTE_REPARSE_POINT`). `ENOENT`
   classifies as `"absent"`; non-directories and symlinks/reparse points classify as
   `"not_a_dir"`.
2. **List entries:** List `dir_fd` on POSIX or `lock_path` on Windows.
   On Windows, if `listdir` raises `PermissionError` during `STATUS_DELETE_PENDING`,
   perform a bounded transient retry rather than reporting `"unexpected"`.
3. **Classify entries:**
   - **0 entries:** `"empty"` (unlocked / in-transition).
   - **1 entry matching `^owner-(<TOKEN>)\.json$`:** Open without following symlinks
     (`O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC` via `dir_fd` on POSIX, refusing
     `ELOOP`/`EMLINK`/`EFTYPE`; on Windows, open with `CreateFileW` using
     `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` and
     `FILE_FLAG_OPEN_REPARSE_POINT` and verify `GetFileInformationByHandle` rejects
     `FILE_ATTRIBUTE_REPARSE_POINT` and `FILE_ATTRIBUTE_DIRECTORY` on the open handle),
     verify `S_ISREG` before reading (planted FIFOs never block), read at most 64 KiB
     plus 1 byte, and validate compatible `mkdir_lock/v1.<minor>` format,
     `record["token"] == filename_token`, `record["lock_name"] == lock_path.name` (or
     same-inode alias), and valid `owner` schema to classify as `"valid"`.
   - **Disappearing entry race:** If stating or opening the sole `owner-<token>.json`
     fails with `ENOENT` or `ESTALE` while the directory is live, **re-list** the
     directory (resolving to `"empty"`, `"absent"`, or the new state)—never
     `"unexpected"`.
   - **Anything else** (2+ entries, non-owner filename, subdirectory/symlink/FIFO,
     corrupt/oversized/deeply-nested JSON, unsupported major format, or
     token/`lock_name` mismatch): `"unexpected"` (fail closed).

### 3. Acquire

1. **Validation and parent check:** Reject `bool`, non-finite, negative, or
   `> threading.TIMEOUT_MAX` values for `timeout` and `poll_interval` with `ValueError`.
   Raise `FileNotFoundError` if `<parent>` is absent unless `make_parents=True`.
2. **Stage:** Generate `<token>`, create `.<name>.locktmp/stage-<token>/` with mode
   `0o775` (umask-masked), and write `owner-<token>.json` (mode `0o664`, umask-masked;
   `O_BINARY` on Windows).
   - **If `fsync=True`:** Flush `owner-<token>.json` (`os.fsync()` on POSIX; Win32
     `FlushFileBuffers` via lazy `ctypes`, falling back to `_commit()` only if `ctypes`
     is unavailable), detach the fd before `close()` so an NFS close-time flush error is
     never masked, and on POSIX open and `os.fsync()` `stage-<token>/`. Suppress
     **only** unsupported-op errnos (`EINVAL`, `ENOTSUP`, `EOPNOTSUPP`, `ENOSYS`,
     `EISDIR` on POSIX; `ERROR_INVALID_FUNCTION`, `ERROR_NOT_SUPPORTED` on Windows) and
     **propagate** all real errors (`EIO`, `ESTALE`, `EACCES`, `EMFILE`, etc.).
   - Record stage `(dev, ino)` with `lstat` (attaching the same-user hint to POSIX
     `PermissionError`). On `ENOENT` (pruned during a pause) or `EEXIST` (lost NFS
     create reply; remove empty dir), re-stage with a fresh token within `deadline`.
3. **Commit:** Run a single `os.rename(stage_dir, lock_path)`—never wrapped in a
   deadline-spanning Windows `PermissionError` spin loop.
   - **Success (post-commit handoff):** Keep bounded rollback armed all the way through
     returning `MkdirLock`. Refresh `lock_path` `mtime` (best effort), prune expired
     sidecars ([Rule 5](#5-sidecar-pruning)) with
     `retention_s = max(300.0, timeout + 300.0)`, try `os.rmdir(.<name>.locktmp)`, and
     return `MkdirLock`. Any error or interrupt before returning `MkdirLock` runs
     bounded rollback of our exact `(token, dev, ino)` via
     [Rule 4](#4-unified-retirement); if rollback fails, log a warning and call
     `exc.add_note(...)` naming `token` and `release_mkdir_lock(...)`.
   - **`ENOENT`** (lost NFSv3 `RENAME` reply or pruned stage): If `stage_dir` still
     exists, re-raise. Otherwise strictly inspect `lock_path`. If `"valid"` with our
     `token` and `(dev, ino)`, finish handoff; if `(dev, ino)` matches but reading is
     inconclusive, retry boundedly and raise `OSError` (triggering rollback) if still
     inconclusive; else discard and re-stage if time remains.
   - **`ENOTDIR`:** Raise `NotADirectoryError` immediately without rollback.
   - **Contention (`EEXIST`, `ENOTEMPTY`, POSIX/SMB `EACCES`/`EPERM`/`EBUSY`, or Windows
     `PermissionError`):** Inspect `lock_path` immediately
     ([Rule 2](#2-lock-path-inspection)):
     - `"valid"` with our own `token` and `(dev, ino)`: finish post-commit handoff.
     - `"not_a_dir"`: raise `NotADirectoryError` immediately.
     - `"empty"` (**platform-agnostic**, covering Windows NTFS, Linux/macOS SMB mounts,
       and POSIX transition races): verify non-symlink and non-reparse-point, call
       `os.rmdir(lock_path)` (suppressing `ENOTEMPTY`, `EEXIST`, `ENOENT`), and retry
       `rename` (allowing **one** post-deadline empty-directory retry so `timeout=0`
       acquires unlocked empty `<lock>`).
     - `"absent"`: retry immediately once; on consecutive `"absent"` (NFSv4 negative
       cache, Windows `STATUS_DELETE_PENDING`), sleep with backoff up to `deadline` (for
       POSIX `EACCES`/`EPERM` onto persistent `"absent"`, raise `PermissionError` with
       the same-user hint).
     - **POSIX cross-user fail-fast:** Compare `lock_path`’s owner UID against our own
       `stage_dir` UID on the same mount.
       If `<lock>` belongs to another user and either `rename` hit `PermissionError` or
       `.<name>.locktmp/` would shut out that user (not UID 0, not owner, not group `wx`
       with matching GID, not other `wx`, **and**
       `os.listxattr(locktmp, follow_symlinks=False)` reports no POSIX/NFSv4 ACL xattrs
       such as `system.posix_acl_access`, `system.posix_acl_default`, or
       `system.nfs4_acl`), raise `PermissionError` immediately with the same-user hint.
     - `"unexpected"`: fail closed; never reclaim.
     - `"valid"` with `reclaim_dead=True` and [Rule 6](#6-scoped-process-liveness)
       proves holder dead: on POSIX, if `<parent>` has the sticky bit (`S_ISVTX`) set
       and either `<lock>` belongs to another UID (while `own_uid != 0`) or on Linux
       `own_uid == /proc/sys/kernel/overflowuid` (unmapped user-namespace UID, while
       `own_uid != 0`), refuse to retire `owner-<token>.json` (log a warning once and
       treat as permission denial); otherwise run [Rule 4](#4-unified-retirement) on the
       dead holder’s `(token, dev, ino)` with at most **one** post-deadline retry after
       a successful retirement.
     - **Timeout or backoff:** Past `deadline`, raise `LockTimeoutError` without
       mutating disk (no filesystem clock-probe file in timeout diagnostics), populating
       `lock_path`, `holder_token`, and `holder_state: LockHolderState`. Otherwise
       refresh `stage_dir` `mtime` every `_STAGE_REFRESH_INTERVAL_S` (75 s) and sleep
       `poll_interval × U(0.5, 1.5)` capped at remaining time using a local/CSPRNG
       jitter source that does not mutate global `random` state.
   - **Any other error or interrupt (`EIO`, `KeyboardInterrupt`):** Run bounded rollback
     of `(token, dev, ino)`, attaching `exc.add_note(...)` on failure, then re-raise.

### 4. Unified Retirement

One protocol serves `MkdirLock.release()`, `release_mkdir_lock(lock_path, token=...)`,
and dead-owner reclaim, serialized per path in-process by a reentrant `threading.RLock`.
`token` MUST match the normative grammar (`ValueError` otherwise).

1. Generate a fresh unique `attempt_id`.
2. **Strict inspect and pin:** Inspect `lock_path` ([Rule 2](#2-lock-path-inspection)).
   Return `False` on `"absent"`, `"empty"`, or mismatched `token` (or mismatched
   `(dev, ino)` when bound by `MkdirLock`). Raise `NotADirectoryError` on `"not_a_dir"`,
   and `OSError` on I/O errors or `"unexpected"` content at the bound inode.
   Keep pinned `lock_fd` open on POSIX.
3. **Ensure and pin `.<name>.locktmp/`:** Ensure `.<name>.locktmp/` exists (retrying up
   to `_LOCKTMP_RACE_RETRIES`) and open pinned `locktmp_fd` on POSIX.
4. **Refresh timestamp (best effort):** `os.utime` on `owner-<token>.json` before
   renaming so long-held locks produce a fresh receipt timestamp.
5. **Atomic owner-file move:** Rename `owner-<token>.json` to
   `.<name>.locktmp/retire-<attempt_id>.json` (`os.rename(..., src_dir_fd=lock_fd,
   dst_dir_fd=locktmp_fd)` on POSIX; reparse-checked path rename on Windows).
   Retry transient Windows sharing-violation `PermissionError` and POSIX/SMB
   `EACCES`/`EPERM`/`EBUSY` for up to 1 second with full re-inspection before each
   retry.
6. **`.locktmp` vanish and lost-reply reconciliation:** On `FileNotFoundError`
   (`ENOENT`), `ESTALE`, or macOS `EINVAL`:
   1. If `.<name>.locktmp/retire-<attempt_id>.json` exists as a regular file with
      matching `token` and `lock_name`, **this caller won** (lost NFSv3/v4.0 `RENAME`
      reply): continue to step 7 and return `True`.
   2. Re-inspect `lock_path` fresh.
      If `owner-<token>.json` is **still present** (and matches `(dev, ino)` if bound),
      `.<name>.locktmp/` vanished under us: close stale `locktmp_fd`, recreate
      `.<name>.locktmp/`, and retry from step 3 (up to `_LOCKTMP_RACE_RETRIES`; raise
      `OSError` if exhausted—never falsely return `False`).
   3. Otherwise another caller already retired `token` (even if `<lock>` is now an empty
      directory with the same inode): close descriptors and return `False` (triggering
      `LockLostError` in `mkdir_lock()`, not `OSError`).
7. **Remove empty `<lock>`:** **Close `lock_fd` BEFORE calling `os.rmdir(lock_path)`**
   (suppressing `ENOTEMPTY`, `EEXIST`, and `ENOENT`).
8. **Remove receipt and empty `.locktmp`:** Unlink `retire-<attempt_id>.json` (via
   `dir_fd=locktmp_fd` on POSIX, suppressing `ENOENT`), **close `locktmp_fd` BEFORE
   `_try_remove_empty_locktmp()`**, attempt `os.rmdir(.<name>.locktmp)`, and return
   `True`.

### 5. Sidecar Pruning

Pruning inspects only `.<name>.locktmp/` (no symlink/reparse following), measures age
against the caller’s freshly touched committed `lock_path` `mtime` (falling back to a
`.locktmp` probe if needed) with `retention_s >= 300.0`, processes at most 64 expired
candidates per acquisition (so a crash storm cannot stall one acquire; any remaining
backlog drains across subsequent acquires), ignores all non-matching names (including
NFS `.nfs*`), and never infers liveness:

1. **`stage-<token>/`:** Age from directory `mtime` (refreshed every 75 s by active
   waiters). If `> retention_s`, verify empty or holding only matching/zero-length
   `owner-<token>.json`, **detach first** via `os.rename(stage-<token>, clean-<id>)`,
   re-verify inside `clean-<id>/`, unlink `owner-<token>.json` if present, and
   `os.rmdir(clean-<id>)`.
2. **`retire-<attempt_id>.json`:** Age from `max(st_mtime, st_ctime)` on POSIX
   (`st_mtime` on Windows).
   If `> retention_s`, verify `S_ISREG` and zero-length or valid compatible JSON with
   matching `lock_name`, then unlink via `dir_fd`.
3. **`clean-<id>/`:** If `> retention_s`, verify empty or holding only
   matching/zero-length `owner-<token>.json`, unlink if present, and
   `os.rmdir(clean-<id>)`.
4. Attempt `os.rmdir(.<name>.locktmp)` (suppressing `ENOTEMPTY`/`ENOENT`).

### 6. Scoped Process Liveness

A reader classifies a validated `owner` as **alive**, **dead** (strictly proven), or
**unknown**; only **dead** allows automatic retirement.
Evaluated in order:

1. **Local scope:** Local node name is non-empty valid text matching `owner["host"]`;
   `owner["machine_id"] == local_machine_id` (both MUST be non-null on Windows);
   `owner["pidns"] == local_pidns` (both non-null on Linux, requiring own-PID-namespace
   `/proc` parsed strictly on `"\n"`); on non-Windows, both `boot_id` values non-null
   and matching (exact UUIDs compared via `.lower()`, or `boot:<seconds>` within `±5` s;
   on Linux, reject `/proc/sys/kernel/random/boot_id` as `null` if its `st_dev` differs
   from `/proc` or it appears as a mount point in `/proc/self/mountinfo`); on Linux,
   read `/proc/thread-self/ns/time` (falling back to `/proc/self/ns/time` only on
   `ENOENT`) and distinguish absent (`ENOENT`, kernel `< 5.6`, matching `null`) from
   unreadable (`EACCES` or other error, which fails closed to **unknown**), requiring
   exact `owner["timens"] == local_timens` otherwise.
   Out-of-scope owners are **unknown** unless rule 6.2 proves them dead.
2. **Earlier boot:** Local node name is non-empty, equals `owner["host"]`, and is not a
   generic name (`localhost`, `localhost.localdomain`, `localhost6`,
   `localhost6.localdomain6`, `(none)`, case-insensitive); both `machine_id` values are
   non-null and equal; `pidns` matches and on Linux equals `pid:[4026531836]`
   (`PROC_PID_INIT_INO` / `PID_NS_INIT_INO`, `0xEFFFFFFC`); and on Linux or macOS both
   `boot_id` values are authentic exact kernel UUIDs whose `.lower()` forms differ →
   **dead**. Any other boot mismatch is **unknown**.
3. **Process probe:** Non-existent PID (`ESRCH`), Linux state `X`/`x`, Linux state `Z`
   with `num_threads <= 1` (field 20 of `/proc/<pid>/stat`; zombie leader with
   `num_threads > 1` is **alive**; `/proc/stat` lines split strictly on `"\n"`), macOS
   `SZOMB` (`proc_pidinfo(PROC_PIDTBSDINFO)`, 136-byte `struct proc_bsdinfo`:
   `pbi_status` at byte 4, start time at bytes 120–135), or Windows signaled handle or
   exit code `!= STILL_ACTIVE` (try
   `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE)` first, falling back to
   `PROCESS_QUERY_LIMITED_INFORMATION` on `ERROR_ACCESS_DENIED`; when `SYNCHRONIZE` is
   granted, `WaitForSingleObject(handle, 0) == WAIT_OBJECT_0` proves the process dead
   even when an exited process with an open handle returns literal exit code `259` /
   `STILL_ACTIVE`, followed by `GetExitCodeProcess` and `GetProcessTimes`; never
   `os.kill(pid, 0)`) → **dead**. `EPERM` or `ERROR_ACCESS_DENIED` → **alive**. On
   Linux, `ENOENT` on `/proc/<pid>/stat` falls through to `os.kill(pid, 0)` for
   `hidepid=2` safety. Any other error → **unknown**.
4. **PID reuse:** Compare `start_ticks` exactly when both are known, else `create_time`
   with `±1.0` s tolerance.
   Recorded start strictly earlier (`<` or earlier by `> 1.0` s) → **dead**; strictly
   later (`>` or later by `> 1.0` s) → **unknown**; otherwise → **alive**.

*Implementation note:* Standard library only; `ctypes` is imported lazily so
`import strif` works without `_ctypes`, and macOS `libc.gethostuuid` declares explicit
`argtypes` and `restype`.

### 7. Process, Thread, Fork, and Signal Ownership

- **Fork-safe `_fork_generation`:** A process-local `_fork_generation` token rotated in
  `os.register_at_fork(after_in_child=...)` (which also resets per-path release
  `RLock`s, alongside a PID check guarding against native C `fork()` calls that bypass
  Python at-fork hooks) is stored on every `MkdirLock` alongside `pid`. Ownership checks
  require both to match, so inherited handles fail in forked children
  (`MkdirLock.release()` raises `RuntimeError`; exiting `with mkdir_lock()` does
  nothing) **even when a PID-1 process forks into a new PID namespace where the child
  also has PID 1**.
- **Per-handle serialization and early/signal release:** Each `MkdirLock` guards
  `_released` and `_released_by_handle` with a reentrant `threading.RLock`. Calling
  `lock.release()` early inside `with mkdir_lock(...) as lock:`—or from a signal handler
  on the same thread—completes without deadlocking and marks
  `_released_by_handle = True` so `with`-block exit skips duplicate release and never
  raises a spurious `LockLostError`.
- **Context-manager exit and non-reentrancy:** Normal `with` exit raises `LockLostError`
  if release returns `False` and propagates `OSError`; if the block raised, release
  loss/error is logged as a warning so the block’s exception propagates.
  Nested acquire of the same path times out with `holder_state == "running"`.

### 8. Error and Adversarial Boundary Semantics

- **Symlinks, NTFS junctions, and FIFOs:** POSIX uses `O_NOFOLLOW | O_CLOEXEC` (refusing
  `ELOOP`, FreeBSD `EMLINK`, and NetBSD `EFTYPE`, plus `O_NONBLOCK` and `S_ISREG` before
  reading regular files); Windows checks `S_ISLNK`, `st_reparse_tag`, and
  `FILE_ATTRIBUTE_REPARSE_POINT`, opening owner/sidecar files with
  `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` and
  `FILE_FLAG_OPEN_REPARSE_POINT` and verifying `GetFileInformationByHandle` on the open
  handle.
- **`ESTALE`, I/O errors, and malformed records fail closed:** Only `ENOENT` means
  absence; `ESTALE`, oversized (`> 64 KiB`), deeply nested, or schema-invalid JSON stays
  untouched on disk (`holder_state == "invalid"`). Untrusted text in error messages is
  filtered by the bounded text rule and truncated.
- **Exception hierarchy and pickling:** `LockTimeoutError` and `LockLostError` inherit
  from `RuntimeError` (not `OSError`) and implement `__reduce__` so attributes survive
  `multiprocessing` and `concurrent.futures`.

* * *

## Format Versioning and Compatibility

`"format"` MUST match `^mkdir_lock/v([1-9][0-9]{0,8})\.([0-9]{1,9})$` (current:
`"mkdir_lock/v1.0"`).

- **Minor versions (`major == 1`, for example `mkdir_lock/v1.1`):** Strictly additive;
  readers MUST accept any `v1.<minor>` and MUST ignore unknown top-level and `owner`
  keys so rolling deployments interoperate cleanly.
- **Other majors (`v2.*`) or missing/unrecognized `"format"`:** Fail closed everywhere;
  inspection reports `"unexpected"` naming the observed format, never reclaiming or
  pruning.

* * *

## Public Python API Surface (`strif` v4.0.0)

- **Top-level `strif` exports (7 symbols):** `mkdir_lock`, `acquire_mkdir_lock`,
  `release_mkdir_lock`, `MkdirLock`, `LockTimeoutError`, `LockLostError`,
  `LockHolderState`.
- **`strif.mkdir_locking` module constants:**

```python
LOCK_OWNER_FILE_PREFIX: str = "owner-"
LOCK_FORMAT_VERSION: str = "mkdir_lock/v1.0"
DEFAULT_LOCK_TIMEOUT_S: float = 30.0
DEFAULT_LOCK_POLL_INTERVAL_S: float = 0.05
```

- **Signatures and types:**

```python
LockHolderState = Literal["running", "contended", "unknown", "dead", "invalid"]

def mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_S,
    poll_interval: float = DEFAULT_LOCK_POLL_INTERVAL_S,
    reclaim_dead: bool = True,
    make_parents: bool = False,
    fsync: bool = False,
) -> Generator[MkdirLock, None, None]: ...

def acquire_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_S,
    poll_interval: float = DEFAULT_LOCK_POLL_INTERVAL_S,
    reclaim_dead: bool = True,
    make_parents: bool = False,
    fsync: bool = False,
) -> MkdirLock: ...

def release_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    token: str,
) -> bool: ...

class MkdirLock:
    lock_path: Path
    token: str
    dev: int
    ino: int
    pid: int
    @property
    def released(self) -> bool: ...
    def release(self) -> bool: ...

class LockTimeoutError(RuntimeError):
    lock_path: Path
    holder_token: str | None
    holder_state: LockHolderState

class LockLostError(RuntimeError):
    lock_path: Path
    token: str
```

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
