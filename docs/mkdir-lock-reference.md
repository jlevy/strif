# Cross-Platform File Locking and Filesystem Concurrency

This document is the design rationale, wire-format specification, and CPython
implementation reference for [`strif.mkdir_locking`](../src/strif/mkdir_locking.py).

Simple, portable cross-process file locking is a notoriously messy problem that has
tripped up systems programmers for decades.
Kernel advisory locks (`flock`, `fcntl`, `LockFileEx`), bare lockfiles, and age-based
lock breaking each carry subtle failure modes—silent host-local degradation on network
mounts, thread-closing lock drops, unlink and ABA races, empty-file windows, and
premature eviction of paused processes.
Because public codebases and training data contain decades of buggy or flaky lock
recipes, file locking is especially confusing and error-prone for coding agents asked to
implement or review concurrency code.
Yet the research documented here boils down to four straightforward takeaways that
should not get lost in the protocol details:

1. **NFS and enterprise/cloud network drives are normal infrastructure:** They are
   stable, standard, and widely deployed—and code written for a “local” path rarely
   stays on a strictly local disk as deployments evolve.
2. **OS advisory locks (`flock`, `fcntl`, `LockFileEx`) generally do not work reliably
   on network drives:** They silently degrade to host-local locks, wedge when a client
   crashes, or break across mounts.
3. **FUSE mounts over object stores or remote transports (`gcsfuse`, `s3fs`,
   `rclone mount`, `sshfs`) are not built for concurrent POSIX I/O or file locking:**
   They funnel POSIX metadata calls through a userspace daemon over non-POSIX HTTP or
   SFTP transports, where missing atomic directory semantics, stale caches, and
   transport stalls cause hangs and races under real concurrent workloads even without
   locks. They are fine for light single-client access, not for production concurrency or
   lock paths (use native conditional writes on object storage, or a real local/NFS/SMB
   volume or database).
4. **Atomic directory operations (`strif.mkdir_lock`) cover the common ground cleanly:**
   `strif.mkdir_lock` provides a drop-in zero-dependency mutex for everyday
   lower-bandwidth cross-process locking (CLIs, developer tools, coding-agent apps)
   across local disks, VM/container volumes, SMB, FAT/exFAT, and default-option
   NFSv3/v4, paired with the primary-source justification and language-neutral
   `mkdir_lock/v1.0` specification so humans and coding agents can validate or adapt it
   without rediscovering the same pitfalls.

It intentionally chooses a **fail-closed** point in the design space (blocking rather
than guessing a holder is dead): automatic crash and reboot recovery for proven-dead
local holders with zero unlocked clutter, while a crashed holder on another host stays
fail-closed until an operator explicitly releases its token via
`release_mkdir_lock(path, token=...)`.

Relative to the closest prior art (`filelock.SoftFileLock` 4.7.0, `flufl.lock` 10.0,
`proper-lockfile` 4.1, Mercurial 7.2, and Git `lockfile.c`), `mkdir_lock/v1.0` provides
three concrete advantages:

1. **ABA-safe reclaim on shared mounts:** Retirement and dead-owner reclaim cannot fall
   into an **ABA race** (the standard concurrency **A → B → A** problem, where `<lock>`
   starts occupied [**A**], is removed [**B**], and is re-acquired at the same path
   [**A** again] by a successor while a delayed actor is paused, tricking it into
   deleting the new live lock)—working on any filesystem with atomic `rename` and
   `rmdir`, including SMB and NFS where Linux and macOS atomic swap (`RENAME_EXCHANGE`)
   is unavailable.
2. **An owner record complete from the first atomic instant:** Publishing a
   pre-populated directory eliminates the empty-marker creation window.
3. **Tighter same-machine identity scoping:** Liveness combines host name, keyed
   machine-ID hash (HMAC), authentic kernel `boot_id` gated by local-filesystem
   verification and boot-time margin, Linux PID and time namespaces, process start ticks
   or kernel creation times, and zombie thread-group checks.

- **Part 1: First-Principles Design Rationale and Lock Selection**—how to choose among
  lock-free replacement, `strif.mkdir_lock`, SQLite WAL (write-ahead log mode) or
  databases, and host-local kernel locks; primary-source evidence on shared-mount
  failures; prior-art comparison; first-principles derivation of the token-named
  owner-file design; operational boundaries, durability, and operator recovery.
- **Part 2: Normative Wire and Interoperability Contract
  (`mkdir_lock/v1.0`)**—language-neutral RFC 2119 specification covering on-disk layout,
  naming and token grammar, JSON owner schema, atomic state transitions, bounded sidecar
  pruning, conservative process liveness, and format versioning.
- **Part 3: Non-Normative CPython Reference Implementation Notes
  (`strif.mkdir_locking`)**—CPython implementation choices (`fsync=True` default, single
  path-based filesystem operations, error classification, prune throttling, identity
  caching, fork and signal ownership), platform verification boundary, and the public
  Python API surface.
- **Appendix: Implementing `mkdir_lock/v1.0` in Rust**—critical Rust standard-library
  syscall traps (`std::fs::rename` on Windows, `File::sync_all()` on macOS, `File::drop`
  on NFS), fork/async guidance, and minimal crate footprint for a wire-interoperable
  port.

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
     (`renameat2(RENAME_NOREPLACE)` on Linux, `renameatx_np(RENAME_EXCL)` on macOS—note
     that macOS ExFAT rejects `RENAME_EXCL` with `ENOTSUP`, encountered by Astral `uv`
     in [`astral-sh/uv#16859`](https://github.com/astral-sh/uv/issues/16859) and fixed
     with a fallback in PR [`#17115`](https://github.com/astral-sh/uv/pull/17115)—or
     `link(2)` then `unlink(temp)` on POSIX/NFS, noting that a crash before `unlink`
     leaves a residual hard link); for lock-free read-modify-write, commit `key/000123`
     and have losers re-read and retry.
     Production tools such as [`astral-sh/uv`](https://github.com/astral-sh/uv) apply
     this pattern first—content-addressed wheel files (`files-v0`) and atomic
     directory/symlink swaps (`archive-v0`, `uv.lock`)—so locks protect only mutable
     shared directories.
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
2. **Portable directory mutex (`strif.mkdir_lock`):** The right default for **everyday
   lower-bandwidth cross-process file locking**—CLIs, developer tools, coding-agent
   apps, repositories, workspaces, and `$HOME`—where local disks and virtualized or
   network-backed mounts (VM and container volumes, SMB, FAT/exFAT, AWS EFS, GCP
   Filestore, and default-option NFSv3/v4) routinely sit behind ordinary user paths, and
   you want one zero-dependency, fail-closed, crash-inspectable multi-file mutex across
   Linux, macOS, and Windows without kernel `lockd` wedges.
3. **SQLite (WAL mode), transactional databases, single-writer daemons, or object-store
   CAS (compare-and-swap conditional writes):** **First choice for hot local
   concurrency** (hundreds or thousands of updates per second to local state).
   Do not reach for raw kernel `flock` or a directory mutex for high-frequency local
   state when SQLite in WAL mode or a single-writer daemon gives ACID transactions,
   reader concurrency, and automatic local crash recovery.
   Use a server transactional database for high-frequency multi-host writes or
   distributed failover needing renewable leases with monotonic **fencing tokens**
   (strictly increasing numbers checked by the storage target to reject stale writers);
   use native conditional writes (`If-None-Match` on S3, `ifGenerationMatch` on GCS) for
   object storage and object-store FUSE (userspace filesystem) mounts (`gcsfuse`,
   `s3fs`, `rclone mount`).
4. **Host-local OS kernel advisory locks (`filelock.FileLock`: `flock` / `LockFileEx`,
   or `F_OFD_SETLK`):** Suitable **only** for known, strictly host-local regular-file
   paths (such as `/run` or private single-host daemon state) when a transactional
   database is unnecessary and you need sub-millisecond local mutual exclusion (~0.03 ms
   per uncontended cycle) with instant kernel release on `SIGKILL` or container restart.
   Follow `py-filelock`’s own host-local regular-file guidance (`filelock.FileLock`
   refuses directory file descriptors and explicitly warns against NFS, SMB, and other
   network filesystems) and observe four hygiene rules:
   1. Lock a **dedicated writable regular file** on a fixed local path—never a renamed
      data file, never `$TMPDIR`, never a network or FUSE mount, and never a path swept
      by `/tmp` cleaners during a hold.
   2. **Never lock a directory file descriptor** (a raw kernel `flock` hazard on Linux
      NFS; `filelock.FileLock` itself refuses directory fds).
   3. **Never use `fcntl(F_SETLK)` or `lockf(3)` in a multi-threaded process.**
   4. **Re-verify `fstat(fd) == lstat(path)` after acquiring the lock** (and never probe
      non-blockingly before recursive deletion on mounts where locks may degrade).

### Why Kernel Locks Fail on Shared and User-Chosen Mounts

Tools built for “local” files routinely run against NFS home directories, cloud POSIX
filestores, SMB shares, or container and VM volumes, where kernel locks degrade silently
or wedge:

- **Linux NFS directory fds silently degrade to host-local locks:** `nfs_dir_operations`
  (`fs/nfs/dir.c`) defines neither `.flock` nor `.lock`. `SYSCALL_DEFINE2(flock)`
  (`fs/locks.c`) sees `f_op->flock == NULL` on an `O_RDONLY` directory fd and falls back
  to local VFS (virtual filesystem) locking (`locks_lock_file_wait()`). No RPC reaches
  the NFS server on NFSv3 or NFSv4; two hosts enter the critical section together
  without error.
- **Linux NFS regular-file traps and mount-option degradation:** Since Linux 2.6.12,
  `nfs_file_operations` (`fs/nfs/file.c`) emulates `flock` with whole-file byte-range
  locks on the server, making `flock` and `fcntl` interact on NFS—and breaking mutual
  exclusion between an NFS client (whose `flock` becomes a POSIX `fcntl` lock on the
  server) and a process running directly on the NFS server using local `flock`
  ([`astral-sh/uv#18073`](https://github.com/astral-sh/uv/issues/18073)). On **NFSv4**,
  `nfs4_proc_lock` (`fs/nfs/nfs4proc.c`, commit `55725513`) enforces `FMODE_WRITE` for
  `F_WRLCK` (`-EBADF` on `O_RDONLY`, which broke `uv 0.10.3` in
  [`astral-sh/uv#18061`](https://github.com/astral-sh/uv/issues/18061)). On **NFSv3**,
  `nfs3_proc_lock` delegates to `nlmclnt_proc` (`fs/lockd/clntproc.c`), where server
  `nlm_fopen` (`fs/nfsd/lockd.c`) checks write permission and maps failures to `-ENOLCK`
  or `-ESTALE`. Mounting with `nolock` or `local_lock=flock`/`all` sets
  `NFS_MOUNT_LOCAL_FLOCK` and silently makes `flock` host-local.
- **NFSv3 NLM (Network Lock Manager, `lockd`/`statd`) dead-client wedges and hangs:**
  The server’s NLM grace period (`fs/lockd/svclock.c`) covers *server* restarts.
  If an NFSv3 *client* crashes without rebooting to send an NSM (Network Status Monitor,
  `statd`) notification (ephemeral container, spot VM, retired host), its NLM locks
  wedge indefinitely until cleared manually; firewalled NLM/statd ports stall blocking
  locks in uninterruptible kernel waits.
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
- **Real-world production evidence (`astral-sh/uv`):** Even a modern Rust CLI that
  avoids locks on its hottest paths (`uv` v0.14.0, using Rust 1.89+
  `std::fs::File::lock` in `crates/uv-fs/src/locked_file.rs` only for mutable cache,
  environment, and tool directories) encounters this entire catalog in the wild: leaving
  `.lock` files on disk permanently—even across `uv cache clean`—to avoid the `flock`
  inode-unlink race ([`#8032`](https://github.com/astral-sh/uv/issues/8032)), NFSv4
  read-only `EBADF` ([`#18061`](https://github.com/astral-sh/uv/issues/18061)), silent
  mutual-exclusion breaks between NFS clients and server-local `flock` processes
  ([`#18073`](https://github.com/astral-sh/uv/issues/18073)), hard failures on Lustre
  mounts without `flock` (`ENOSYS`,
  [`#13626`](https://github.com/astral-sh/uv/issues/13626)) and Aliyun `ossfs`
  (`EOPNOTSUPP`, [`#13302`](https://github.com/astral-sh/uv/issues/13302)), NFS `.nfs*`
  silly-rename cleanup errors
  ([`#12036`](https://github.com/astral-sh/uv/issues/12036)), and blocking `flock`
  waiters exhausting Tokio’s 512-thread blocking pool past `UV_LOCK_TIMEOUT`
  ([`#22348`](https://github.com/astral-sh/uv/issues/22348)).

### Comparison with Alternative Locking Mechanisms

Choosing a file lock depends on which filesystems your users actually run on and whether
you prefer fail-closed mutual exclusion over timer-based leases.
Here is how `strif.mkdir_lock` compares with the major alternatives:

| Feature | `strif.mkdir_lock` | `filelock.FileLock` | `filelock.SoftFileLock` (4.7) | `filelock.StrictSoftFileLock` (4.7) | `flufl.lock` (10.0) | `proper-lockfile` (4.1) | Git `.lock` | SQLite WAL |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Safe on local Linux, macOS, Windows | ✅ | ✅ | ✅ | ✅ | ⚠️ (Win unlink) | ✅ | ✅ | ✅ |
| Safe on default-option NFS (v3/v4) | ✅ | ❌ | ❌ | ⚠️ (`noac` only) | ⚠️ (TTL / ABA) | ❌ | ⚠️ (lost reply) | ❌ |
| Safe on SMB and FAT/exFAT | ✅ | ❌ | ⚠️ (no break) | ❌ (needs link) | ❌ (needs link) | ❌ | ✅ | ❌ |
| Never evicts a paused (`SIGSTOP`/sleep) holder | ✅ | ✅ (local) | ✅ (no TTL) | ✅ | ❌ (15 s TTL) | ❌ (10 s mtime) | ✅ | ✅ |
| Auto-recovers after local `SIGKILL` / crash | ✅ | ✅ (kernel) | ⚠️ (local only) | ❌ (manual) | ⚠️ (TTL) | ⚠️ (mtime) | ❌ (manual) | ✅ |
| ABA-safe release and reclaim | ✅ | ⚠️ (unlink race) | ⚠️ (local only) | ✅ | ❌ | ❌ | ⚠️ (no reclaim) | ✅ |
| Owner record complete at birth | ✅ | ❌ (none) | ❌ (empty gap) | ✅ | ✅ | ❌ (none) | ❌ (empty gap) | N/A |
| Zero leftover files when unlocked | ✅ | ❌ (stays) | ✅ | ❌ (`.filelock/`) | ✅ | ✅ | ✅ | ❌ (DB files) |
| Detects external lock loss (`LockLostError`) | ✅ | ❌ | ❌ | ❌ | ❌ | ⚠️ (callback) | ❌ | ✅ (tx error) |
| Hot local throughput (~10k+ ops/sec) | ❌ (~1–3 ms) | ✅ (~0.03 ms) | ⚠️ (~0.5–2 ms) | ❌ (30+ syscalls) | ❌ | ❌ | ⚠️ | ✅ |
| Async, reentrant, or sticky-`/tmp` multi-user | ❌ | ✅ | ✅ | ⚠️ (async/sticky) | ❌ | ⚠️ (async) | ❌ | ❌ |
| Safe on object-store FUSE (`gcsfuse`/`s3fs`) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Source size (LOC) | ~4.4k (`mkdir_locking.py`; core `strif` ~2.7k) | ~16.1k (69-file pkg) | ~16.1k (69-file pkg) | ~16.1k (69-file pkg) | ~0.7k (2 files) | ~0.5k (4 files) | ~1.4k C (internal) | Stdlib C engine |
| Runtime dependencies | 0 | 0 | 0 | 0 | 2 (`psutil`, `atpublic`) | 3 (npm) | Internal to Git | 0 (stdlib) |
| Design | Staged `rename` of `<lock>/owner-<token>.json`; release moves only the token file out before `rmdir`. | Kernel advisory lock (`flock` / `LockFileEx`) on a dedicated regular file. | `O_CREAT \| O_EXCL` marker file with local `RENAME_EXCHANGE` dead-PID takeover. | Multi-file `os.link` Lamport doorway (Windows `FileRenameInfo`) under `.filelock/claims/`. | `link(2)` claim file with client-clock `utime` TTL lease expiry. | Empty `mkdir` directory refreshed by a periodic `utimes` mtime heartbeat. | `O_CREAT \| O_EXCL` `<target>.lock` committed atomically via `rename`. | Local ACID database using `fcntl` byte-range locks and WAL shared memory. |
| Maturity | New (Dec 2026; `strif` 11+ yrs) | ~13 yrs (since 2014) | ~11 yrs base; v4 reclaim ~2 mos | ~5 mos (since Jul 2026) | 16+ yrs (since 2010) | ~12 yrs (inactive since 2021) | 20+ yrs (since 2006) | 16+ yrs (WAL since 2010) |
| Project link | [jlevy/strif](https://github.com/jlevy/strif) | [tox-dev/filelock](https://github.com/tox-dev/filelock) | [tox-dev/filelock](https://github.com/tox-dev/filelock) | [tox-dev/filelock](https://github.com/tox-dev/filelock) | [warsaw/flufl.lock](https://gitlab.com/warsaw/flufl.lock) | [moxystudio/node-proper-lockfile](https://github.com/moxystudio/node-proper-lockfile) | [git/git](https://github.com/git/git) | [sqlite.org/wal](https://www.sqlite.org/wal.html) |

*(Verified firsthand against `tox-dev/filelock` v4.7.0 `4e5a605`, `flufl.lock` 10.0.0
`12d06149`, `node-proper-lockfile` v4.1.2 `9f8c303c`, Mercurial 7.2, and Git
`lockfile.c` `dec13ab6`; default-option NFSv4.2, NFSv3, and SMB 3.0 behavior is
live-verified in CI via `.github/workflows/verify-network-fs.yml` — see
[Verification Boundary](#verification-boundary).)*

**What each row means:**

- **“Safe on default-option NFS (v3/v4)”** means mutual exclusion and recovery work on
  ordinary NFS mounts without requiring special client mount options (`noac`,
  `lookupcache=none`) or synchronized clocks:
  - `filelock.FileLock` (`flock` / `LockFileEx`) is **❌**: its own docs warn against NFS
    and SMB, raw `flock` degrades silently to host-local on `nolock` or directory fds
    (`filelock.FileLock` itself refuses directory fds), and crashed NFSv3 clients can
    wedge NLM locks.
  - `filelock.SoftFileLock` (4.7) is **❌**: `O_EXCL` creation works, but stale-lock
    recovery needs `RENAME_EXCHANGE` and is disabled on NFS, POSIX release uses an
    `lstat`→`unlink` race, and `filelock`’s own docs place NFS outside its guarantee.
  - `filelock.StrictSoftFileLock` (4.7) is **⚠️**: its multi-file hard-link doorway
    (Lamport turn-taking algorithm) is ABA-free and NFS-CI-verified, but requires
    `noac,lookupcache=none` mount options (disabling NFS attribute and lookup caching,
    not default options) and has manual-only `force_break()` recovery.
  - `flufl.lock` (10.0) is **⚠️**: built for NFS via `link(2)`, but uses client-clock
    TTL (time-to-live) leases (15 s default; requires NTP; DST `mktime` hazard), has
    documented `_break()`/`unlock()` ABA races, is not fork-safe, and raises
    `AlreadyLockedError` on a lost NFSv3 `LINK` reply.
  - `proper-lockfile` (4.1) is **❌**: mixes server and client clocks on NFS with zero
    `ESTALE` handling, and its empty-dir `rmdir` / unguarded `unlock` can delete a live
    successor.
  - Git `.lock` (`lockfile.c`) is **⚠️**: single-file `O_EXCL` + `rename` works on
    NFSv3+, but a lost `CREATE` reply strands `<target>.lock` and `lockfile.c` uses
    single-threaded globals with zero `SIGKILL` recovery.
  - SQLite WAL (default POSIX VFS, which uses `fcntl` byte-range locks and WAL shared
    memory—not `flock`; its non-default `unix-dotfile` VFS uses a bare lock directory)
    is **❌** on NFS/SMB because mutable SQLite databases corrupt or stall over network
    filesystems.
- **“Safe on SMB and FAT/exFAT”** requires primitives that do not depend on POSIX hard
  links (`link(2)`), symlinks, or `RENAME_EXCHANGE`. `StrictSoftFileLock` and
  `flufl.lock` are **❌** because they require atomic hard links; `FileLock` is **❌** due
  to SMB mandatory-locking and sharing traps; `SoftFileLock` is **⚠️** because POSIX
  stale recovery is disabled on SMB.
- **“Safe on object-store FUSE (`gcsfuse`/`s3fs`)”** is **❌** for *every* filesystem
  lock: object-store FUSE mounts lack atomic directory rename and drop kernel locks to
  host-local VFS. Use native conditional writes (`If-None-Match` on S3,
  `ifGenerationMatch` on GCS) or a server database instead.
- **“Never evicts a paused holder”** distinguishes fail-closed mutexes from timer-based
  leases. `flufl.lock`, `proper-lockfile`, and `filelock.SoftFileLease` (4.7, which
  tracks liveness via a daemon `utime` heartbeat and `on_compromise` callback) all evict
  a live holder paused by `SIGSTOP`, GC, or laptop sleep without a fencing token.
  `SoftFileLock` is safe only when its optional `lifetime=` parameter is unset.
- **“Auto-recovers after local `SIGKILL` / crash”** and **“ABA-safe release and
  reclaim”**: `strif.mkdir_lock` reclaims proven-dead same-host holders (checking host,
  `machine_id`, `boot_id`, PID namespace, and start time/ticks—plus local-FS earlier
  boots) by moving only `owner-<token>.json`, so a delayed reclaimer can never delete a
  successor. `SoftFileLock` (4.7) performs local dead-PID reclaim via `RENAME_EXCHANGE`
  on local Linux/macOS and Windows (without `machine_id` or zombie checks, disabled on
  NFS/SMB) and never auto-reclaims an empty marker left by a `SIGKILL` between `open`
  and `write`. (Mercurial 7.2’s internal `host:pid` symlink lock is complete at birth
  when symlinks exist, but is not a standalone library, uses blind `unlink` release, and
  checks only hostname and PID namespace.)
- **“Source size (LOC) and Runtime dependencies”** measures shipping implementation code
  (excluding test suites).
  `strif.mkdir_lock` is a single self-contained, zero-dependency module (~4.4k LOC in
  `mkdir_locking.py`, alongside ~2.7k LOC across 5 files for core `strif`)—just over a
  quarter of `filelock` 4.7.0’s ~16.1k LOC across 69 files, while avoiding native
  C-extension dependencies like `flufl.lock`’s `psutil`.
- **“Maturity”** is verified from repository and release history as of December 2026:
  `strif.mkdir_lock` itself is brand new (`v4.0`, Dec 2026, inside `strif`, which dates
  to Sep 2015). By comparison, `filelock.FileLock` (~13 yrs, Feb 2014), `flufl.lock`
  (16+ yrs, `2.0` Nov 2010 with earlier Bazaar history), SQLite WAL (16+ yrs, Jul 2010),
  and Git `lockfile.c` (20+ yrs, Jun 2006) have over a decade of production deployment;
  `proper-lockfile` dates to Jul 2014 but has had no release since `4.1.2` (Jan 2021).
  Within `filelock` 4.7.0, the newer soft-lock protocols are also recent: `SoftFileLock`
  dates to Jul 2015, but its owner metadata (`3.22.0`, Feb 2026) and `RENAME_EXCHANGE`
  recovery (`4.2.1`, Oct 2026) are months old, and `StrictSoftFileLock` arrived in
  `3.30.0` (Jul 2026).

**When to use each:**

- **`strif.mkdir_lock`**: The default for everyday lower-bandwidth cross-process file
  locking (CLIs, developer tools, coding-agent apps) whose paths may span local
  POSIX/Windows disks, VM/container volumes, SMB, FAT/exFAT, and default-option
  NFSv3/v4—giving you ABA-safe shared-mount reclaim, a record complete at birth, tighter
  same-machine scoping, `LockLostError`, zero dependencies, and zero unlocked clutter.
- **SQLite WAL (or a server transactional database)**: First choice for hot local
  concurrency (thousands of operations per second) and structured state, or for
  multi-host failover requiring monotonic fencing tokens.
- **`tox-dev/filelock` v4.x**: Choose `FileLock` when you need sub-millisecond
  host-local regular-file kernel locks (~0.03 ms), `asyncio` integration, reentrancy, or
  untrusted multi-user sticky-`/tmp` co-tenancy; choose `SoftReadWriteLock` when you
  need shared reader-writer locks with monotonic fencing on NFS/EFS.
- **Native object-store CAS (`If-None-Match` / `ifGenerationMatch`)**: Required on
  object storage and object-store FUSE mounts (`gcsfuse`, `s3fs`, `rclone mount`).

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
`rename(stage_dir, lock_path)` ensures every lock is born **non-empty** with complete
owner metadata. Renaming onto a *non-empty* directory fails atomically (`ENOTEMPTY` or
`EEXIST` on POSIX; `EEXIST`/`PermissionError` on Windows/SMB), preventing any contender
from overwriting a held lock.

### 2. Why Moving `<lock>/owner-<token>.json` Beats Directory-Rename Release

No OS provides atomic `rename_if_inode_equals` or `rmdir_if_inode_equals`. Protocols
that release or reclaim by renaming `<lock>` itself suffer from the standard concurrency
**ABA race** (so named for the state sequence **A → B → A** at one shared location):
Actor 1 inspects dead holder 1 at `<lock>` (state **A**) and pauses (GC, laptop sleep,
stale NFS `acdirmin`/`acdirmax` directory-entry [dentry] cache, or Windows path alias);
Actor 2 removes `<lock>` (state **B**); successor 2 acquires a fresh live lock at the
same `<lock>` pathname (which looks like state **A** again); Actor 1 resumes and renames
successor 2’s live `<lock>` out of the way, admitting a second holder.
Blocking that race under directory-rename release requires deterministic tombstone
directories, hazard-pointer guard files, guard-owner liveness checks, and 300-second
post-release clutter.

`mkdir_lock/v1.0` eliminates ABA **by construction** by **never renaming `<lock>` on
release or dead-owner reclaim**. Every retirement moves **only** the token-named owner
file out of `<lock>`, removes `<lock>` if empty, and deletes the receipt:

```text
1. rename(<lock>/owner-<token>.json, .<name>.locktmp/retire-<attempt_id>.json)
   # Fallback if .<name>.locktmp cannot be created or entered (ENOSPC/EDQUOT/EACCES/EPERM):
   # unlink(<lock>/owner-<token>.json)
2. rmdir(<lock>)                                 # ignores ENOTEMPTY / EEXIST / ENOENT
3. unlink(.<name>.locktmp/retire-<attempt_id>.json)
4. rmdir(.<name>.locktmp)                        # optional cleanup; ignores ENOTEMPTY / ENOENT
```

Every concurrent race resolves safely in one server-atomic step:

- **Delayed actor versus successor `B`:** Actor 1’s rename (or fallback `unlink`) names
  `owner-A.json` explicitly.
  Even under arbitrarily stale NFS dentry caches or Windows path aliases, `<lock>` now
  holds `owner-B.json`, so the server returns `ENOENT` or `ESTALE` and leaves `B`
  untouched.
- **No `(st_dev, st_ino)` binding needed:** Because every retirement targets the exact
  token filename rather than an inode pair captured at acquisition, holders release
  cleanly across automounter or NFS remounts and FAT, exFAT, or SMB `noserverino` inode
  reloads.
- **Delayed `rmdir(<lock>)`:** If Actor 1 removes `owner-A.json` and pauses before
  `rmdir(<lock>)` while `B` acquires `<lock>` (replacing the empty directory or creating
  a new one with `owner-B.json`), Actor 1’s delayed `rmdir(<lock>)` atomically fails
  with `ENOTEMPTY`/`EEXIST` because `B`’s directory is non-empty.
- **Zero tombstones or hazard guards:** No deterministic tombstone directory,
  hazard-pointer guard file, guard liveness scan, or 300-second post-release directory
  clutter is required.

Step 1 normally **renames** `owner-<token>.json` into
`.<name>.locktmp/retire-<attempt_id>.json` rather than unlinking in place for two
reasons:

1. **NFS `.nfsXXXX` silly-rename immunity:** Unlinking an open file on NFSv3/v4 (such as
   `owner-<token>.json` while a waiter inspects it) triggers a client “silly-rename” to
   `.nfsXXXX` *inside the same directory*. Inside `<lock>`, a `.nfsXXXX` file keeps
   `<lock>` non-empty and stalls contenders.
   Moving the file out via `rename` never silly-renames inside `<lock>`; any `.nfsXXXX`
   from unlinking `retire-<attempt_id>.json` lands harmlessly inside `.<name>.locktmp/`,
   ignored by strict sidecar patterns and removed once the reader closes its fd.
2. **Exact per-caller lost-reply receipt (NFSv3 / NFSv4.0 `RENAME`):** Because each
   retirement uses a unique `attempt_id`, if the server commits step 1 and its reply is
   lost, the caller’s retry gets `ENOENT` and finds its own `retire-<attempt_id>.json`
   with matching `token`. Exactly one caller—the winner—returns `true`; concurrent
   operators or reclaimers with other `attempt_id` values return `false`.

When `.<name>.locktmp/` cannot be created or entered (`ENOSPC`, `EDQUOT`, `EACCES`,
`EPERM`), falling back to direct token-named `unlink(<lock>/owner-<token>.json)`
followed by `rmdir(<lock>)` remains equally ABA-safe and compatible with all `v1.0`
peers.
It trades away only those two properties on the degraded path so holders can still
release locks when a disk fills up or quota is exhausted.

### Sidecar Directory `.<name>.locktmp/` and Empty-Directory Tradeoff

Keeping transient sidecars inside `<parent>/.<name>.locktmp/` keeps `<parent>` clean,
limits sidecar scans to `O(1)` entries rather than scanning `<parent>`, converges
automatically to one inode on case-insensitive APFS/NTFS volumes, adds only 9 bytes of
filename overhead, and sorts chronologically via UTC-timestamped tokens.
Conforming implementations tolerate `.<name>.locktmp/` vanishing concurrently and may
remove it via `rmdir` whenever empty (giving zero unlocked steady-state clutter) or
leave it empty across cycles.

Because retirement empties `<lock>` before `rmdir(<lock>)`, an **empty** directory at
`<lock>` is an explicit unlocked or in-transition state.
On POSIX, the next acquirer’s `rename(stage_dir, lock_path)` atomically replaces an
empty `<lock>` directory; on Windows NTFS and Linux/macOS SMB mounts (where renaming
onto an existing empty directory fails), an acquirer observing an empty directory
verifies it is not a symlink or Windows junction/reparse point, calls `rmdir(<lock>)`,
and retries `rename`. Non-empty unrelated directories remain strictly protected
(`ENOTEMPTY` / invalid).
Consequently, `mkdir_lock` must never share `lock_path` with bare-`mkdir` callers:
migrating an existing lock path requires a **non-rolling cutover** (stop all
old-protocol callers and clear leftover files before the first `mkdir_lock` caller
runs).

* * *

## Semantics, Boundaries, and Intentional Omissions

### Fail-Closed Local Scope and Intentional Omissions in `v1.0`

- **Local-scope dead-owner recovery:** With `reclaim_dead=True` (default), automatic
  reclaim applies only to holders proven dead on **this machine** (`host` and
  `machine_id`) in **this PID namespace**—either in the current boot, or on Linux’s
  initial PID namespace (`pid:[4026531836]`) and macOS in an earlier boot **only when**
  the lock sits on a verified local-only filesystem and the token’s UTC timestamp
  strictly precedes this boot time minus 60 s (see
  [Conservative Process Liveness Contract](#24-conservative-process-liveness-contract)).
  Locks stranded by a container restart, a host reboot under a container or WSL2, a
  reboot on a network or shared-VM mount, a reboot without a readable machine ID, or a
  remote host crash remain held until an operator releases them by token—the same
  fail-closed end state as an NLM dead-client wedge, but visibly inspectable and cleared
  in one call.
- **Intentional omissions in `v1.0` (no synthetic instance IDs, no timed leases):**
  `v1.0` omits synthetic environment-variable instance IDs, explicit override IDs, and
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
- **Unique machine IDs and cloned images:** Cloned Linux and macOS VMs, container
  images, CI runners, and microVM sandboxes routinely share a baked `/etc/machine-id`
  and identical hostname while booting independently with distinct kernel `boot_id`
  UUIDs. Restricting earlier-boot reclaim to verified local-only filesystems plus the
  60-second boot-time margin prevents live Linux/macOS clones on a shared mount from
  reclaiming each other’s locks across different `boot_id`s. Windows lacks a kernel boot
  UUID (run `sysprep` so cloned Windows VMs on SMB have unique `MachineGuid`s), and
  within the same boot identity (such as live RAM-snapshot-cloned microVMs or
  checkpoint/restore (`CRIU`) restores), unique machine IDs or hostnames are still
  required unless callers pass `reclaim_dead=False`. Both hostname and machine ID are
  read live on each acquire/reclaim probe (never cached for the process lifetime) so
  processes already running before a snapshot immediately pick up rotated identities.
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
  (or an equivalent POSIX/NFSv4 ACL). Sticky directories (such as `/tmp`, `/run/lock`,
  `/dev/shm`, where only an entry’s owner can remove or rename it) cannot host
  cross-user locks because non-owners cannot rename onto or `rmdir` another user’s
  directory. Outside this precondition the protocol fails closed; when `.<name>.locktmp/`
  is blocked by permissions or disk-full errors, a holder can still retire its own
  `owner-<token>.json` via the direct-`unlink` fallback.
- **Foreign entries inside `<lock>/`:** If an external actor—such as Finder
  (`.DS_Store`), macOS AppleDouble metadata (`._*`), Windows Explorer (`Thumbs.db`), an
  indexer, or an NFS silly-rename (`.nfs*`)—places a foreign non-owner entry inside a
  held `<lock>/`, the holder or an operator verifying `owner-<token>.json` can still
  retire `owner-<token>.json` cleanly instead of remaining trapped holding the lock.
  Implementations never blindly delete unknown foreign entries: after retirement,
  `rmdir(<lock>)` leaves the foreign entries in place and reports the leftovers clearly.
  Those foreign entries prevent new acquisitions until removed.
- **Killed processes on Linux SMB mounts:** If a process is killed with `SIGKILL` while it
  reads a lock’s record, the Linux client can leave the file open on the server until the
  share is unmounted.
  The next release can then take about 35 s, until Samba gives up on that handle.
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
- **Not for `sshfs` / SFTP FUSE mounts:** Explicitly **unsupported**, verified against
  `libfuse/sshfs` (`sshfs-3.7.3`: `sshfs.c`, `cache.c`) and OpenSSH `sftp-server.c`:
  - **Mutual-exclusion break with `workaround=rename`:** `sshfs` enables
    `rename_workaround = 1` by default on macOS (`sshfs.c:4176`) and disables it only
    when the server advertises `posix-rename@openssh.com`. Without that extension, a
    contended `rename(stage, <lock>)` renames the live holder’s `<lock>` directory aside
    to `<lock><10-random-digits>` (`sshfs.c:2506-2522`) and grants a second holder the
    lock.
  - **20-second uninvalidated directory cache:** `sshfs` defaults to `dir_cache = 1`
    with 20 s `stat`/`dir` timeouts (`cache.c:607-609`), serves `os.listdir()` from RAM
    without close-to-open revalidation, and never invalidates cache entries on a failed
    `rename` (`cache.c:454-460`), blinding peer mounts to holder turnover and recovery.
  - **Lossy SFTP v3 errors and missing POSIX metadata:** OpenSSH `errno_to_portable()`
    (`sftp-server.c:261-292`) collapses `ENOTEMPTY`, `EEXIST`, `ENOSPC`, `EDQUOT`, and
    `EXDEV` into `SSH2_FX_FAILURE` (mapped by `sshfs` to `EPERM`, breaking cross-user
    and absent-lock contention handling) and maps `ENAMETOOLONG` to
    `SSH2_FX_BAD_MESSAGE` (`EBADMSG`); SFTP v3 carries no `ctime`
    (`st_ctime = st_mtime`, `sshfs.c:913`), applies `sftp-server`’s own `umask`, lacks
    `fsyncdir` and `mkfifo`, and uses 1-second timestamp granularity.
- **SQLite on NFS and SMB:** Keep mutable SQLite databases on local storage.
  Per the SQLite URI spec, `file:<path>?mode=ro&immutable=1` disables all locking and
  change detection and is safe **only** on strictly write-once snapshot files.
- **Timed leases are not mutexes:** Unfenced age-based expiry admits two live holders
  after pauses or partitions; pair timed leases with monotonic **fencing tokens**
  enforced by the storage target.
- **Parent directories and process ownership:** `<parent>` must exist unless
  `make_parents=True`. Locks are non-reentrant and belong strictly to the acquiring
  process.

### Performance, Durability, and Timeouts

- **Durability (`fsync=True` default in `strif`) and measured cost:** Unlike
  `strif.atomic_write_text()` (which overwrites an *existing* file, triggering ext4’s
  `auto_da_alloc` data flush on rename), `mkdir_lock` publishes by renaming a staging
  directory onto a *non-existent* `<lock>` path.
  On delayed-allocation filesystems such as default-mount ext4 (which can record a
  rename in the journal before flushing new file bytes to disk), skipping `fsync` lets a
  power cut roughly 6–36 seconds into a hold leave a 0-byte `owner-<token>.json` inside
  `<lock>/` that fails closed forever as `"invalid"`, defeating earlier-boot recovery.
  `strif.mkdir_lock()` and `acquire_mkdir_lock()` therefore default to `fsync=True`
  (with `fsync=False` available as an explicit opt-out for latency-sensitive local
  try-lock loops). On Linux virtio ext4, an uncontended cycle measures ~2.25 ms with
  `fsync=True` versus ~1.31 ms with `fsync=False` (~0.9–2 ms extra paid **once per
  acquisition**, not per poll); on local external macOS APFS with `fsync=False`, a cycle
  takes ~2.5 ms versus ~0.03 ms for local `flock(2)`. Rotating disks and network mounts
  add media or round-trip latency; prefer coarse critical sections and `poll_interval`
  of 0.25–1.0 s on network mounts.
  Caveat on macOS: `fsync()` transfers data to the drive without flushing its volatile
  write cache; only `fcntl(F_FULLFSYNC)` orders across power loss, at tens of
  milliseconds per call, which `strif` does not invoke (matching SQLite’s default
  `fullfsync=OFF`). Zero-length sidecars in `.<name>.locktmp/` are pruned after
  retention expires; releases are not flushed.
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
    container/namespace, unverified local PID, or an inspection I/O error such as
    `EMFILE` or `EIO`); retry within busy budget, then escalate (checking any reported
    errno).
  - `"dead"`: holder proven dead but not reclaimed (`reclaim_dead=False`, timeout
    reached first, or permission denial); retry once if `reclaim_dead=True` timed out
    mid-reclaim, else escalate without blindly enabling `reclaim_dead` on cloned-machine
    deployments.
  - `"invalid"`: on-disk content was read and rejected as corrupt, unsupported format,
    or foreign entries; escalate ([Operator Recovery](#operator-recovery), step 2).

* * *

## Operator Recovery

When automatic reclaim does not apply, `LockTimeoutError` (`holder_token`) and
`ls <lock_path>/` (which displays `owner-<token>.json` directly) identify the holder.
On machines whose hostname changes across networks (common on macOS under DHCP), exact
host matching fails closed to `"unknown"` for locks written under an earlier hostname
until an operator releases them by token.

1. **Valid record, holder gone:** Confirm out of band that `host` and `pid` in
   `owner-<token>.json` have exited, then call
   `release_mkdir_lock(lock_path, token="<checked token>")`. Always pass the token of
   the holder you verified—never a token re-read at release time (a fresh read can name
   a new live successor).
   Stale or duplicate calls return `False` harmlessly.
   **Never `rm -r` `<lock_path>`**: deleting `owner-<token>.json` in place exposes an
   empty directory or deletes a successor’s lock.
2. **Unexpected content or foreign leftovers (`holder_state == "invalid"`):** No API
   bypass exists by design.
   First confirm that `lock_path` is the intended path and inspect what it contains: it
   may be ordinary data, a held lock with a foreign file inside, or a lock written by a
   newer format version (upgrade instead of removing it).
   Only for a real leftover, stop every caller using `lock_path`, then remove
   `<lock_path>/` and `.<name>.locktmp/`.
3. **Failed acquisition rollback or release failure after body exception:** If
   `acquire_mkdir_lock()` raises after a commit attempt and bounded rollback fails, or
   if context-manager exit fails to release while propagating a body exception, `strif`
   logs a warning and attaches an exception note (`__notes__`) naming `token` and the
   `release_mkdir_lock(...)` call; local contenders with `reclaim_dead=True` can also
   reclaim it once that process exits.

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
  [`libfuse/sshfs`](https://github.com/libfuse/sshfs) (`sshfs-3.7.3`: `sshfs.c`,
  `cache.c`), [`openssh/openssh-portable`](https://github.com/openssh/openssh-portable)
  (`sftp-server.c`), [SQLite URI (`immutable=1`)](https://www.sqlite.org/uri.html),
  [`Stebalien/tempfile`](https://github.com/Stebalien/tempfile) (`persist_noclobber`),
  [`astral-sh/uv`](https://github.com/astral-sh/uv) (v0.14.0, commit `088beee1`:
  `crates/uv-fs/src/locked_file.rs`, `crates/uv-cache/src/lib.rs`, issues `#8032`,
  `#12036`, `#13302`, `#13626`, `#16859`, `#18061`, `#18073`, `#22348`).

* * *

# Part 2: Normative Wire and Interoperability Contract (`mkdir_lock/v1.0`)

This part is the language-neutral wire and interoperability specification for
`mkdir_lock/v1.0`. Independent implementations in Python, TypeScript, Go, Rust, or other
languages that satisfy Part 2 interoperate safely on shared lock paths.

The key words **MUST**, **MUST NOT**, **REQUIRED**, **SHOULD**, **SHOULD NOT**, and
**MAY** in Part 2 are to be interpreted as described in RFC 2119.

## 2.1 On-Disk Layout, Paths, and Naming Grammar

For a lock at `<parent>/<name>`:

- **`<parent>/<name>/` (the lock directory):** While held, contains one regular owner
  file `<parent>/<name>/owner-<token>.json`. An **empty** `<parent>/<name>/` directory
  is an explicit unlocked or in-transition state.
- **`<parent>/.<name>.locktmp/` (the sidecar directory):** Administration directory on
  the same filesystem as `<parent>/<name>/`. **Implementations MUST tolerate
  `.<name>.locktmp` vanishing concurrently and MAY remove it when empty.** When present,
  `.<name>.locktmp/` contains only three protocol-owned entry types:
  - **`stage-<token>/owner-<token>.json`:** Pre-populated staging directory published
    into `<parent>/<name>/` by one atomic directory rename.
  - **`retire-<attempt_id>.json`:** Per-attempt retirement receipt moved atomically out
    of `<parent>/<name>/`, then unlinked immediately; crash leftovers age out under
    [Section 2.3.4](#234-bounded-sidecar-pruning).
  - **`clean-<id>/`:** Used only when pruning an expired `stage-<token>/` directory
    (detach-first rename before unlinking `owner-<token>.json` so a paused acquirer
    cannot publish an emptied staging directory).
- **Recommended permissions:** Writers SHOULD create `owner-<token>.json` with mode
  `0o664` (umask-masked) and directories (`<name>/`, `stage-<token>/`,
  `.<name>.locktmp/`) with mode `0o775` (umask-masked; never world-writable `0o777`).
- **Ignored foreign sidecars:** Any entry inside `.<name>.locktmp/` not matching the
  three protocol patterns above (including NFS `.nfs*` silly-rename files) is foreign
  and MUST NOT be modified or deleted.
- **Recommended `.gitignore` entries:** Name lock paths `*.lock` and ignore both:

```gitignore
# mkdir_lock/v1.0 lock directories and sidecar directories
*.lock/
.*.locktmp/
```

### Strict Token Grammar and Timestamp Extraction

Every `<token>`, `<attempt_id>`, and `<id>` MUST match the normative regex:

```text
^[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-z]{1,24}$
```

This represents `<YYYYMMDD>T<HHMMSS>Z-<ffffff>-<base36>`: a fixed-width UTC timestamp
with 6-digit fractional microseconds followed by a lowercase base36 random suffix
(lowercase alphanumeric outside `T` and `Z`, safe on case-insensitive APFS and NTFS).

- **Entropy and length:** Writers SHOULD generate at least 96 bits of cryptographic
  entropy in `<base36>` (producing tokens of at most 43 bytes).
  Readers MUST accept any token matching the regex above (up to 48 bytes, keeping
  `retire-<id>.json` at most 60 bytes).
- **Recognized protocol filenames:**
  - Inside `<lock>/` and `stage-<token>/`: `^owner-(<TOKEN>)\.json$`
  - Inside `.<name>.locktmp/`: `^stage-(<TOKEN>)$`, `^retire-(<TOKEN>)\.json$`, and
    `^clean-(<TOKEN>)$`
- **UTC timestamp extraction:** To extract `token_utc_time` (required by
  [Section 2.4](#24-conservative-process-liveness-contract)), readers MUST parse the
  leading `<YYYYMMDD>T<HHMMSS>Z-<ffffff>` prefix as a valid UTC calendar date and time
  in Unix seconds. Impossible calendar values (such as month `13`, day `32`, or second
  `60`) MUST be treated as unparsable and MUST fail closed to `unknown` for time-gated
  checks.

### Bounded Text, Path Anchoring, and Name Validation

A valid **text** string contains at most 255 Unicode code points and none of:
U+0000–U+001F, U+007F–U+009F, U+D800–U+DFFF, U+061C, U+200E, U+200F, U+2028, U+2029,
U+202A–U+202E, or U+2066–U+2069 (controls, surrogates, line/paragraph separators, and
bidirectional controls).

Before performing filesystem mutations, implementations MUST validate the lock path:

1. Reject empty paths and raw trailing `.` or `..` components before normalization.
2. Anchor relative paths against the working directory at call time without
   dereferencing a final symlink, so later working-directory changes cannot strand
   release and a symlink at `<lock>` fails as not a directory.
3. Validate `<name>`:
   - Non-empty valid **text** (non-UTF-8 POSIX byte sequences and unpaired Windows
     UTF-16 surrogates MUST be rejected), not `.` or `..`, containing neither `/` nor
     `\`.
   - **No trailing `.` or `' '` (ASCII space):** Rejected cross-platform to avoid
     POSIX/Win32/SMB alias divergence.
   - **No Windows DOS reserved device names:** Reject `CON`, `PRN`, `AUX`, `NUL`,
     `COM1`–`COM9`, and `LPT1`–`LPT9` (case-insensitive), bare or followed by optional
     ASCII spaces before the first `.` (such as `nul.lock` or `CON .lock`), enforced
     cross-platform.
   - **No reserved sidecar names:** Reject names starting with `.` and ending with
     `.locktmp` under ASCII case folding plus U+212A KELVIN SIGN (`\u212a` → `k`).
   - **Filesystem length limit:** Reject `<name>` whose UTF-8 byte length exceeds the
     target filesystem’s `NAME_MAX - 9` (246 bytes on `NAME_MAX = 255`; 134 bytes on
     eCryptfs `143`) with a name-too-long error (`ENAMETOOLONG`); implementations MAY
     enforce this either up front (via `pathconf`) or by propagating `ENAMETOOLONG` when
     creating `.<name>.locktmp`.

## 2.2 Owner Record JSON Schema and Versioning

`owner-<token>.json` is the sole JSON record format in `mkdir_lock/v1.0`: a strict RFC
8259 UTF-8 JSON object (no non-standard `NaN`, `Infinity`, or `-Infinity` tokens
anywhere, including unknown keys) whose serialized byte length MUST NOT exceed **64
KiB** (65,536 bytes).
Readers MUST reject records larger than 64 KiB, invalid UTF-8, malformed or non-standard
JSON, or non-object top-level values.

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

### Top-Level Fields and Versioning

- **`format` (REQUIRED):** String matching
  `^mkdir_lock/v([1-9][0-9]{0,8})\.([0-9]{1,9})$`. Writers conforming to this
  specification emit `"mkdir_lock/v1.0"`.
  - **Minor versions (`major == 1`, such as `mkdir_lock/v1.1`):** Strictly additive.
    Readers MUST accept any `mkdir_lock/v1.<minor>` record and MUST ignore unknown
    top-level and `owner` keys.
  - **Unsupported major versions (`v2.*`) or missing/malformed `format`:** Readers MUST
    fail closed (treat the record as invalid; never reclaim or prune).
- **`token` (REQUIRED):** String matching the normative token grammar; MUST equal
  `<token>` in the filename `owner-<token>.json`.
- **`owner` (REQUIRED):** JSON object defined below.
- **`lock_name` (OPTIONAL, informational):** Writers SHOULD emit `lock_name` set to the
  lock directory’s basename `<name>` for human debugging.
  Readers MUST NOT reject a record for a missing, differently cased, or mismatched
  `lock_name`, and MUST NOT require a same-inode alias check.

### `owner` Object Fields

| Field | Requirement | Type and Normative Semantics |
| --- | --- | --- |
| `host` | REQUIRED | Non-empty valid **text**: node name (`uname().nodename` on POSIX; `GetHostNameW` or `GetComputerNameExW(ComputerNamePhysicalDnsHostname)` on Windows—the mixed-case, untruncated DNS host label matching CPython `socket.gethostname()`, not 15-char uppercase NetBIOS `GetComputerNameW` and not an FQDN). Generic names (`localhost`, `localhost.localdomain`, `localhost6`, `localhost6.localdomain6`, `(none)`, case-insensitive) never qualify for earlier-boot reclaim. If the OS returns an empty or text-invalid node name, writers MUST emit `"(none)"` and readers whose own node name is empty or invalid MUST NOT match local scope. |
| `pid` | REQUIRED | Integer in `[1, 2^32 - 1]` (JSON booleans excluded): process identifier. |
| `machine_id` | OPTIONAL nullable | Non-empty valid **text** or `null`: keyed HMAC-SHA256 digest of the platform machine identifier (defined below). |
| `boot_id` | OPTIONAL nullable | Non-empty valid **text** or `null`: authentic Linux `/proc/sys/kernel/random/boot_id` UUID (rejected if bind-mounted), macOS `sysctl kern.bootsessionuuid` UUID (or `boot:<kern.boottime seconds>`), or Windows diagnostic `boot:<floor(now - GetTickCount64() / 1000)>`. |
| `pidns` | OPTIONAL nullable | Non-empty valid **text** or `null`: Linux `readlink("/proc/self/ns/pid")` when `/proc` belongs to the writer’s PID namespace (below); `null` elsewhere. |
| `timens` | OPTIONAL nullable | Non-empty valid **text** or `null`: Linux `readlink("/proc/thread-self/ns/time")` (falling back to `/proc/self/ns/time` on `ENOENT`); `null` elsewhere. |
| `start_ticks` | OPTIONAL nullable | Integer in `[0, 2^64 - 1]` (JSON booleans excluded) or `null`: Linux field 22 (`starttime`) of `/proc/<pid>/stat` in the writer’s time namespace. |
| `create_time` | OPTIONAL nullable | Finite number `> 0` (JSON booleans excluded) or `null`: process start time in Unix seconds (Linux `btime + start_ticks / CLK_TCK`; macOS `proc_pidinfo(PROC_PIDTBSDINFO)`; Windows `GetProcessTimes`). |

Readers MUST treat omitted optional nullable keys identically to `null`, while strictly
validating type and syntax whenever present and non-null.
Writers MUST emit `null` for `start_ticks` or `create_time` unless computed accurately
(within 1 s for `create_time`). **Linux writer rule:** Linux writers MUST emit
`start_ticks` whenever they emit `create_time`; if `start_ticks` is unavailable,
`create_time` MUST be `null`.

- **Exact kernel `boot_id` UUIDs:** An exact kernel `boot_id` matches
  `^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$`
  (case-insensitive). Readers MUST lowercase both sides before comparing.
  `boot:<seconds>` and non-UUID strings are never exact kernel UUIDs.
- **`machine_id` derivation (normative):** Strip surrounding ASCII whitespace from the
  raw platform identifier bytes and encode the first 32 lowercase hex digits of
  `HMAC-SHA256(key=identifier_bytes, msg=UTF8("strif.mkdir_lock/v1.0 machine_id"))`:
  - **Linux:** `/etc/machine-id`, falling through to `/var/lib/dbus/machine-id` if
    `/etc/machine-id` is missing, unreadable, malformed, uninitialized, or all zeros (32
    lowercase hex digits, not all zeros).
  - **macOS:** Hardware UUID (`gethostuuid()`, not all zeros) formatted as an uppercase
    hyphenated UUID (`XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX`).
  - **Windows:** `MachineGuid` under `HKLM\SOFTWARE\Microsoft\Cryptography` (64-bit
    registry view, read as `REG_SZ`, stripping any trailing NULs and surrounding ASCII
    whitespace, preserving case verbatim, encoded as UTF-8).
  - **Test vectors:** `0123456789abcdef0123456789abcdef` →
    `5a9a182042c56695cf713a69f79b8cd2`; `B5C3A1E2-7F4D-4E21-9A6B-3C8D2E1F0A9B` →
    `fd8f00f2013789e0b3f44fe997729a41`.
- **Linux `/proc` own-PID-namespace rule:** `/proc` matches the caller’s PID namespace
  only when `NStgid:` in `/proc/self/status` (split strictly on LF `\n`, never `\r` or
  Unicode line separators, so embedded line breaks in task names cannot forge fields)
  lists exactly one PID equal to the caller’s PID (falling back to
  `readlink("/proc/self")` matching the decimal PID string).
  Otherwise, writers MUST emit `pidns`, `start_ticks`, and `create_time` as `null` and
  readers MUST classify owners as `unknown`.

## 2.3 Atomic State Transitions

All transitions MUST refuse symlinks, NTFS junctions, and reparse points at `<lock>/`,
`.<name>.locktmp/`, `stage-<token>/`, `clean-<id>/`, and `owner-<token>.json`, and MUST
verify regular-file type without blocking before reading `owner-<token>.json` or
`retire-<attempt_id>.json` (so planted FIFOs or device nodes never hang callers).

### 2.3.1 Publish (Acquire)

1. **Stage:** Create `<parent>/.<name>.locktmp/stage-<token>/` (retrying transient
   errors if `.<name>.locktmp/` vanished concurrently) and write `owner-<token>.json`
   containing the complete JSON record.
   Writers SHOULD flush `owner-<token>.json` (and `stage-<token>/` on POSIX) to durable
   storage before committing whenever post-power-loss reboot recovery is required.
2. **Commit:** Atomically execute `rename(stage-<token>, <lock>)`.
   - **Success:** The caller holds `<lock>` with `<token>`. If an error or interruption
     occurs after commit before control returns to the caller, the caller SHOULD run
     bounded retirement of its exact `<token>`.
   - **Lost-reply and contention reconciliation:** After `ENOENT` (possible lost NFSv3
     `RENAME` reply or pruned stage) or after contention errors (`EEXIST`, `ENOTEMPTY`,
     `EACCES`, `EPERM`, `EBUSY`), if inspecting `<lock>/` observes a valid
     `owner-<token>.json` with the acquirer’s own `<token>`, the acquirer MUST treat the
     commit as succeeded and complete handoff cleanly rather than stranding its own
     lock.
     The same holds for the `<token>` of an earlier stage of this acquisition that
     vanished after a commit attempt.
   - **Empty `<lock>/`:** An empty non-symlink `<lock>/` is unlocked/in-transition.
     On POSIX, `rename(stage-<token>, <lock>)` atomically replaces it; on filesystems
     where renaming onto an existing empty directory fails (Windows NTFS, SMB), an
     acquirer observing an empty non-symlink `<lock>/` MAY remove it via `rmdir(<lock>)`
     and retry `rename`. Implementations MUST NOT remove non-empty unrelated
     directories.
   - **Dead-owner reclaim:** If automatic reclaim is enabled and
     [Section 2.4](#24-conservative-process-liveness-contract) proves the observed
     holder `dead`, the contender MAY retire the dead holder’s `<token>` via
     [Section 2.3.3](#233-release-and-dead-owner-reclaim) and retry `rename`.
   - **Timeout:** On timeout, implementations MUST NOT retire a live or unknown holder
     and MUST NOT write probe files or mutate non-empty lock directories.
     If inspection clears an unlocked empty `<lock>/`, an implementation MAY attempt at
     most one post-deadline `rename` to claim it.

### 2.3.2 Inspection

Inspection classifies `<lock>/` without changing the contents of any held lock.
On a filesystem not verified as local, a waiter may set the timestamps of `<lock>/`,
`.<name>.locktmp/`, and `<parent>/` to refresh a stale client view:

- **Absent (`ENOENT`):** Unlocked.
- **Symlink, reparse point, or non-directory:** Fail immediately as not a directory.
  Where a filesystem can report a wrong type for a moment (Linux SMB), an implementation
  MAY check a non-directory again first, and MAY report a timeout if the caller’s
  deadline comes before it can be sure.
- **0 entries:** Empty (unlocked or in-transition).
- **Regular file `owner-<token>.json` (`<= 64 KiB`, valid `mkdir_lock/v1.<minor>` JSON,
  matching `<token>`, valid `owner` schema):**
  - If it is the **sole** entry in `<lock>/`: valid held lock.
  - If **foreign non-owner entries** (such as `.DS_Store`, `._*`, `Thumbs.db`, or
    `.nfs*`) also appear in `<lock>/`: contenders MUST fail closed (not re-acquire and
    MUST NOT blindly delete foreign entries); however, a caller retiring that exact
    `<token>` MUST still be permitted to retire `owner-<token>.json`
    ([Section 2.3.3](#233-release-and-dead-owner-reclaim)).
- **Disappearing entry:** If stating or opening `owner-<token>.json` inside a live
  `<lock>/` fails with `ENOENT` or `ESTALE`, readers MUST re-list `<lock>/` rather than
  classifying it as invalid.
- **Transient I/O failure:** An inspection I/O error (such as `EMFILE` or `EIO`) MUST
  NOT be classified as invalid on-disk content; it MUST fail closed as `unknown`.
- **Anything else** (non-owner entries with no valid owner file, multiple owner files,
  symlink/FIFO owner file, corrupt or oversized JSON, unsupported major format, or token
  mismatch): invalid (fail closed; never auto-reclaimed).

### 2.3.3 Release and Dead-Owner Reclaim

One token-named retirement transition serves holder release, operator release by token,
and dead-owner reclaim:

- **Authorization by token only (no `(st_dev, st_ino)` binding):** Retirement MUST be
  authorized solely by exact presence of `<lock>/owner-<token>.json` matching the target
  `<token>`. Implementations MUST NOT refuse release because `<lock>/`’s
  `(st_dev, st_ino)` changed since acquisition (such as after automounter or NFS
  remounts, or FAT/exFAT/SMB `noserverino` inode reloads).
- **Normal retirement via sidecar receipt:**
  1. Generate a fresh unique `<attempt_id>` matching the token grammar.
  2. Verify `<lock>/` is a real directory containing a valid `owner-<token>.json` for
     the target `<token>`. If `<lock>/` is absent, empty, or holds a different token,
     return `false`. Foreign non-owner siblings alongside `owner-<token>.json` MUST NOT
     block retiring `owner-<token>.json`.
  3. Ensure `.<name>.locktmp/` exists (tolerating concurrent removal).
  4. Best-effort refresh `owner-<token>.json`’s modification timestamp so long-held
     locks produce a fresh receipt timestamp.
  5. Atomically execute
     `rename(<lock>/owner-<token>.json, .<name>.locktmp/retire-<attempt_id>.json)`.
  6. **Reconcile `ENOENT`, `ESTALE`, or macOS `EINVAL`:**
     - If `.<name>.locktmp/retire-<attempt_id>.json` exists as a regular file with
       matching `token`, this caller won (lost `RENAME` reply): proceed to step 7 and
       return `true`.
     - Otherwise, if `<lock>/owner-<token>.json` is still present, `.<name>.locktmp/`
       vanished concurrently: recreate it and retry boundedly from step 3.
     - Otherwise, another actor already retired `<token>`: return `false`.
  7. Attempt `rmdir(<lock>)` (suppressing `ENOENT`, and suppressing `ENOTEMPTY`/`EEXIST`
     when a successor already holds `<lock>`).
  8. Unlink `.<name>.locktmp/retire-<attempt_id>.json` (suppressing `ENOENT`), MAY
     attempt `rmdir(.<name>.locktmp)` when empty, and return `true`.
- **Degraded direct-`unlink` fallback:** When `.<name>.locktmp/` cannot be created or
  entered due to space, quota, or permission errors (`ENOSPC`, `EDQUOT`, `EACCES`,
  `EPERM`), callers MAY fall back to direct token-named
  `unlink(<lock>/owner-<token>.json)` followed by `rmdir(<lock>)`. This fallback is
  equally token-safe and interoperable with all `v1.0` peers.
  Callers SHOULD NOT use it for a refused rename (`EIO`) on Linux SMB mounts, where the
  delete can stay pending and block `<lock>`.
- **Foreign siblings left behind:** After retiring `owner-<token>.json`, if
  `rmdir(<lock>)` fails because foreign non-owner entries remain (and no
  `owner-<token>.json` for a successor is present), implementations MUST NOT blindly
  delete those foreign entries and SHOULD report the leftover entries clearly so an
  operator can inspect and remove them.

### 2.3.4 Bounded Sidecar Pruning

Implementations MAY prune expired protocol-owned entries inside `.<name>.locktmp/`
strictly by age, never by liveness inference:

- **Minimum retention:** Retention MUST be at least **300 seconds**; when waiting with a
  positive timeout, implementations SHOULD use at least `max(300s, timeout + 300s)`, and
  active waiters SHOULD refresh `stage-<token>/` `mtime` periodically well inside that
  window (for example, every 75 s).
- **Age anchor:** Age SHOULD be measured against a current timestamp from the same mount
  (such as the committed `<lock>/` `mtime`), using `mtime` for `stage-<token>/` and
  `clean-<id>/`, and `max(st_mtime, st_ctime)` on POSIX (`st_mtime` on Windows) for
  `retire-<attempt_id>.json`.
- **Detach-first staging cleanup:** Before unlinking any file inside an expired
  `stage-<token>/`, a pruner MUST first atomically `rename(stage-<token>, clean-<id>)`
  so a paused acquirer can never publish an emptied staging directory into `<lock>/`. It
  MAY then unlink `owner-<token>.json` inside `clean-<id>/` and remove `clean-<id>/`
  with `rmdir`.
- **Strict scope:** Pruners MUST only remove entries matching `^stage-(<TOKEN>)$`,
  `^retire-(<TOKEN>)\.json$`, or `^clean-(<TOKEN>)$`, MUST NOT follow symlinks or
  reparse points, and MUST ignore all other names (including `.nfs*`).

## 2.4 Conservative Process Liveness Contract

**Fundamental rule: Implementations MUST NEVER judge an owner `dead` without positive
proof.** A reader classifies a validated `owner` as `alive`, `dead`, or `unknown`. Any
unreadable metadata, ambiguous OS error, clock anomaly, or out-of-scope host MUST yield
`unknown`. Only `dead` permits automatic retirement.

Evaluate in order:

1. **Same-host scope:**
   - Local node name is non-empty valid **text** equal to `owner.host`.
   - `owner.machine_id` equals local `machine_id` (both MUST be non-null on Windows).
   - On Linux, `owner.pidns` equals local `pidns` (both non-null, with own-PID-namespace
     `/proc`), and `owner.timens` equals local `timens` (distinguishing absent `ENOENT`
     on kernels `< 5.6`, which matches `null`, from unreadable errors such as `EACCES`,
     which MUST fail closed to `unknown`). On non-Linux, `owner.pidns` MUST be `null`.
   - On non-Windows, both `boot_id` values are non-null and match (exact kernel UUIDs
     compared lowercase, or `boot:<seconds>` within `±5` s; on Linux,
     `/proc/sys/kernel/random/boot_id` MUST be rejected as `null` if its `st_dev`
     differs from `/proc` or it appears as a mount point in `/proc/self/mountinfo`).
   - If same-host scope fails, classify as `unknown` unless Rule 2 below proves `dead`.
2. **Earlier-boot reclaim (strictly gated):** A differing `boot_id` on an otherwise
   matching host proves the holder `dead` ONLY when **all** of the following hold:
   - `owner.host` equals the local node name, is non-empty valid **text**, and is not a
     generic name (`localhost`, `localhost.localdomain`, `localhost6`,
     `localhost6.localdomain6`, `(none)`, case-insensitive).
   - Both `machine_id` values are non-null and equal.
   - On Linux, `owner.pidns` matches local `pidns` and equals the initial PID namespace
     `pid:[4026531836]` (`PROC_PID_INIT_INO` / `PID_NS_INIT_INO`, `0xEFFFFFFC`).
   - On Linux or macOS, both `boot_id` values are authentic exact kernel UUIDs (on
     Linux, verified not bind-mounted) whose lowercase forms differ.
   - **Verified local-only filesystem:** The lock resides on a filesystem verified to be
     strictly local (non-network, non-shared-VM):
     - **Linux:** Both `statfs` filesystem magic AND the mount’s filesystem type in
       `/proc/self/mountinfo` (matched by the path’s mount ID, not `st_dev`, which btrfs
       subvolumes do not share with mountinfo) MUST belong to a strict local-only
       allow-list (excluding NFS, CIFS/SMB, FUSE, virtiofs, 9p, overlayfs, shared VM
       folders, and unknown types), failing closed if mountinfo cannot be resolved.
       Checking both prevents passthrough filesystems such as `9p` (`v9fs`) from
       spoofing a local host `statfs` magic (such as `EXT4_SUPER_MAGIC`).
     - **macOS:** `statfs` sets `MNT_LOCAL` and the filesystem type excludes virtual,
       network, and shared-VM types.
   - **Boot-time margin:** `token_utc_time` parsed from `<token>` is a valid UTC
     timestamp and strictly precedes the local machine’s current boot time minus a
     60-second clock-skew margin: `token_utc_time < boot_time - 60s`.
   - Any other boot mismatch MUST classify as `unknown`.
   - *Rationale:* Cloned VMs, container images, and microVM sandboxes frequently share a
     baked `/etc/machine-id` and identical hostname while booting independently with
     distinct kernel `boot_id`s. A verified local-only filesystem cannot be mounted
     read-write by two live kernels simultaneously, whereas shared network, virtiofs, or
     FUSE mounts can; requiring `token_utc_time < boot_time - 60s` adds defense-in-depth
     even if a filesystem is hard to classify, while failing safely to `unknown` on
     backward clock steps.
3. **Process existence and zombie check (same boot):**
   - Positive proof of `dead`: nonexistent PID (`ESRCH`), Linux state `X`/`x`, Linux
     state `Z` with `num_threads <= 1` (a zombie thread-group leader with
     `num_threads > 1` MUST be classified `alive`), macOS `SZOMB`, or Windows signaled
     process handle (`WaitForSingleObject(handle, 0) == WAIT_OBJECT_0` when
     `SYNCHRONIZE` is granted) or exit code `!= STILL_ACTIVE` (implementations MUST NOT
     use POSIX-emulated `kill(pid, 0)` on Windows).
   - Permission denial probing an existing process (`EPERM`, `ERROR_ACCESS_DENIED`)
     proves the PID exists → `alive`.
   - On Linux, `ENOENT` reading `/proc/<pid>/stat` MUST fall through to `kill(pid, 0)`
     so `hidepid=2` `/proc` mounts (which hide other users’ `/proc/<pid>` entries) do
     not falsely treat other users’ live processes as dead.
   - Any other error → `unknown`.
4. **PID reuse check:**
   - **Linux:** Compare `start_ticks` exactly when both recorded and live values are
     known: recorded `<` live → `dead`; recorded `>` live → `unknown`; equal → `alive`.
     **A Linux record with `create_time` and `start_ticks: null` MAY confirm a matching
     running process or return `unknown`, and MUST NEVER be judged `dead`.** (Linux
     derives process wall-clock start time from `/proc/stat` `btime + start_ticks /
     CLK_TCK`, and `btime` shifts whenever the wall clock steps forward under NTP or VM
     resume, making a live process appear newer than its recorded `create_time`.)
   - **macOS and Windows:** Both kernels retain an absolute process creation timestamp
     (`proc_pidinfo(PROC_PIDTBSDINFO)` on macOS; `GetProcessTimes` on Windows), so
     comparing `create_time` with a `±1.0` s tolerance is sound: recorded start earlier
     by `> 1.0` s → `dead`; later by `> 1.0` s → `unknown`; within `±1.0` s → `alive`.

* * *

# Part 3: Non-Normative CPython Reference Implementation Notes (`strif.mkdir_locking`)

> **Non-Normative:** This part documents implementation choices and the public API of
> the `strif.mkdir_locking` CPython reference implementation.
> Independent `mkdir_lock/v1.0` implementations are bound only by Part 2.

## Default Durability (`fsync=True`)

`mkdir_lock()` and `acquire_mkdir_lock()` default to `fsync=True` (with `fsync=False` as
an explicit opt-out), intentionally differing from
`strif.atomic_write_text(fsync=False)`:

- **Why the defaults differ:** `atomic_write_text()` renames a staged file over an
  *existing* file, which triggers ext4’s `auto_da_alloc` implicit data flush; even if a
  data file were lost, only that file is affected.
  `mkdir_lock` renames a staging directory onto a *non-existent* `<lock>` path, which
  does not trigger `auto_da_alloc`. In loopback ext4 power-cut experiments with
  `fsync=False`, holds aged 6–36 seconds left a 0-byte `owner-<token>.json` on disk that
  failed closed forever as `"invalid"`, disabling earlier-boot recovery for every
  contender. With `fsync=True`, every sampled power cut left either an absent lock or a
  complete, automatically reclaimable record.
- **Cost and flush mechanics:** The flush costs ~0.9–2 ms paid **once per acquisition**
  (not once per poll).
  On POSIX, `strif` calls `os.fsync()` on `owner-<token>.json`, detaches the fd before
  `close()` so NFS close-time flush errors are never masked, and calls `os.fsync()` on
  `stage-<token>/`. On Windows, it calls Win32 `FlushFileBuffers` via lazy `ctypes`,
  falling back to `_commit()` only if `ctypes` is unavailable.
  Only unsupported-operation errnos (`EINVAL`, `ENOTSUP`, `EOPNOTSUPP`, `ENOSYS`,
  `EISDIR` on POSIX; `ERROR_INVALID_FUNCTION`, `ERROR_NOT_SUPPORTED` on Windows) are
  suppressed; real errors (`EIO`, `ESTALE`, `EACCES`, `EMFILE`) propagate.

## Single Path-Based Implementation and Handle Design

Because every mutation in `mkdir_lock/v1.0` targets an explicit `owner-<token>.json`
filename, `strif.mkdir_locking` uses one path-based implementation rather than parallel
pinned-directory-fd and path-based layers:

- **POSIX:** `lstat` checks plus `O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC` (refusing
  `ELOOP`, FreeBSD `EMLINK`, and NetBSD `EFTYPE`) and `S_ISREG` verification before
  reading files.
- **Windows:** `lstat` checks (`S_ISLNK`, `st_reparse_tag`,
  `FILE_ATTRIBUTE_REPARSE_POINT`) plus Win32 `CreateFileW` with
  `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE`,
  `FILE_FLAG_OPEN_REPARSE_POINT`, and `FILE_FLAG_BACKUP_SEMANTICS`, verifying
  `GetFileInformationByHandle` on the open handle to reject reparse points and
  directories.
- **Minimal public handle:** `MkdirLock` exposes only `lock_path`, `token`, `released`,
  and `release()` publicly; it does not expose or bind `(st_dev, st_ino)` or `pid`.

## Runtime Behavior, Performance, and Ownership

- **I/O error classification:** Inspection distinguishes filesystem I/O failures (such
  as `EMFILE` or `EIO`) from invalid on-disk content, surfacing `LockTimeoutError` with
  `holder_state="unknown"` and the observed errno rather than `"invalid"`.
- **Empty-directory retry pacing:** When an empty `<lock>/` cannot be removed by
  `os.rmdir()` (such as an empty mount point or a Windows/SMB open handle), waiters
  sleep for the jittered poll interval instead of spinning at 100% CPU, retrying
  immediately only after `os.rmdir()` succeeds.
- **Prune throttling:** Post-acquisition sidecar pruning runs at most once per
  `retention_s / 4` per lock path per process, is skipped for `timeout=0`, and processes
  at most 64 expired candidates per pass so crash leftovers do not slow steady-state
  acquisitions.
- **Per-fork cached owner identity:** Truly process-constant identity fields (`boot_id`,
  `pidns`, `timens`, and own start metadata) are cached per fork generation, while
  `host` (via live `os.uname().nodename` / `socket.gethostname()`, bypassing Python’s
  cached `platform.node()`) and `machine_id` are read live on each acquire/reclaim probe
  so processes running across a VM snapshot restore or hostname change immediately pick
  up rotated identities.
  Linux liveness compares `start_ticks` before reading `/proc/stat` `btime`, avoiding
  repeated `/proc` scans on every contention poll.
- **Windows liveness (`SYNCHRONIZE`):** `OpenProcess` requests
  `PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE` first (falling back to
  `PROCESS_QUERY_LIMITED_INFORMATION` on `ERROR_ACCESS_DENIED`), checking
  `WaitForSingleObject(handle, 0) == WAIT_OBJECT_0` before `GetExitCodeProcess` so an
  exited process returning exit code `259` (`STILL_ACTIVE`) while another handle stays
  open is accurately detected as dead.
- **Parameter validation and jitter:** `timeout` and `poll_interval` reject `bool`,
  non-finite, negative, or `> threading.TIMEOUT_MAX` values with `ValueError`. Backoff
  sleeps `poll_interval × U(0.5, 1.5)` capped at remaining time using a local/CSPRNG
  jitter source that does not mutate global `random` state.
- **Process, thread, fork, and signal ownership:**
  - Per-path retirement is serialized in-process by a reentrant `threading.RLock`. Each
    `MkdirLock` also guards its own release state with a reentrant `threading.RLock`, so
    calling `lock.release()` early inside `with mkdir_lock(...) as lock:`—or from a
    same-thread signal handler—completes without deadlocking and skips duplicate release
    on `with`-block exit without raising a spurious `LockLostError`.
  - Fork safety combines `os.register_at_fork(after_in_child=...)` (rotating an internal
    fork-generation token and resetting per-path `RLock`s) with an `os.getpid()` check
    (guarding against native C `fork()` calls that bypass Python at-fork hooks).
    Inherited handles fail in forked children (`MkdirLock.release()` raises
    `RuntimeError`; exiting `with mkdir_lock()` is a no-op) even when a PID-1 process
    forks into a new PID namespace where the child also has PID 1.
  - Normal `with` exit raises `LockLostError` if release returns `False` and propagates
    `OSError`. If the block raised, release loss or failure is logged as a warning and
    annotated on the propagating exception (`exc.add_note(...)`) naming `token` and
    `release_mkdir_lock(...)`. Nested acquire of the same path times out with
    `holder_state == "running"`.
- **Standard library only and pickling:** `ctypes` is imported lazily so `import strif`
  works without `_ctypes`, and macOS `libc.gethostuuid` declares explicit `argtypes` and
  `restype`. `LockTimeoutError` and `LockLostError` inherit from `RuntimeError` (not
  `OSError`) and implement `__reduce__` so attributes survive `multiprocessing` and
  `concurrent.futures`.
- **Network-mount dentry and Linux CIFS/SMB 3.0 resilience:**
  - On default-caching Linux NFSv3/v4.2 (`acdirmin` is 30 s), `_ensure_locktmp_dir()`,
    `_prepare_stage_dir()`, `_retire_lock()`, and `_reconcile_lost_rename()` revalidate
    the parent directory (`os.listdir`) on transient `ENOENT`/`ESTALE`, purge stuck
    stale `.locktmp/` positive dentries via `os.rmdir` on `ESTALE`, and fall back to
    token-safe direct `unlink` if `.locktmp/` remains `ESTALE` during release.
  - On Linux 7.0, NFSv4 directory delegations let a client keep a stale entry for
    `.locktmp/` or `<lock>` after another mount of the same export on the same host
    replaced it, for as long as the delegation lasts.
    Using a stale `.locktmp/` fails with `ENOENT` although `mkdir` returns `EEXIST`; a
    stale `<lock>` reads as absent, empty, or `ESTALE` although the publish `rename`
    finds it taken. Listing the parent does not clear this.
    Setting the timestamp of the entry and of its parent does, so the library does that
    after such a contradiction.
  - On Linux `cifs.ko` mounts (`SMB_SUPER_MAGIC`, `CIFS_SUPER_MAGIC`,
    `SMB2_SUPER_MAGIC`), transient `EIO` (`STATUS_SHARING_VIOLATION`) and `ENOTDIR`
    contended rename collisions are retried (a symlink fails at once, and a real regular
    file after about 2 s; if the timeout ends first, `acquire` raises `LockTimeoutError`,
    because the answer may be wrong); release retries a refused
    retire rename for up to 60 s, or until the acquire deadline when it reclaims a dead
    holder’s lock, and does not unlink the record in place; mid-inspection
    synthetic `st_ino` shifts (`noserverino` or `cifs_autodisable_serverino`) never trigger
    spurious `LockLostError`; and ephemeral Linux CIFS `.__smb*` silly-rename
    placeholders are ignored during inspection and release cleanup.
  - The Linux SMB client can leak a server handle when a process is killed while it opens
    a file: `smb2_handle_cancelled_mid()` looks up the tree ID in the reply header, which
    an asynchronous reply does not carry, so it never sends the close.
    The handle stays open until the share is unmounted.
    An in-place `unlink` of a record with such a handle stays pending inside `<lock>` and
    blocks the lock for good, while a rename succeeds once the server gives up on the
    handle (35 s on Samba).
    An open record can also refuse that rename (`EIO`).
    On these mounts, each process therefore remembers a valid record after reading it, and a
    waiter with a timeout of 2 s or more does not read the record of a holder that it first
    saw less than 2 s ago, unless its deadline has passed.
    Recovering a lock whose holder just died can take 2 s longer as a result.
    With `timeout=0`, recovery tries the rename only once, so a refusal ends the attempt.
  - The Linux SMB client can also keep a phantom `.locktmp/` that is gone on the server, if
    it looked the directory up while another client deleted it.
    `mkdir` then returns `EEXIST`, and using the directory fails with `ENOENT`, with no time
    limit.
    After repeated failures the library renames a new `<parent>/.<token>.locktmp/` onto
    it, which clears the phantom.
    A process killed between those two calls leaves that empty directory behind; it is
    not pruned and can be deleted.

## Verification Boundary

- **Local OS CI (`ci.yml`):** Linux (ext4; Python 3.11–3.15), macOS (APFS), and Windows
  (NTFS). [`tests/test_mkdir_locking.py`](../tests/test_mkdir_locking.py) runs
  multi-thread and multi-process counter oracles, real dead-owner reclaim, real Linux
  PID namespaces via `unshare` (`STRIF_REQUIRE_NAMESPACE_TESTS=1`), independent
  machine-ID cross-checks (`/etc/machine-id`, `ioreg`, `reg query`), fork-into-new-PID-1
  ownership checks, and deterministic fault-injection replays (lost NFSv3 `RENAME`,
  `ESTALE`, stale directory views, one wrong answer at each release step, `.locktmp`
  vanish races, empty-`<lock>` races, Linux SMB
  `EIO`/`ENOTDIR`/`.__smb*`/synthetic-`st_ino` shifts, NFS close-time flush errors,
  post-commit interrupts).
  Time namespaces are tested with synthetic values only.
- **Live-executed network-filesystem CI (`verify-network-fs.yml`):** Runs on PRs
  touching lock or harness files, on a weekly schedule, and as a pre-release gate in
  `publish.yml` without slowing down everyday `ci.yml` runs.
  On Ubuntu 24.04 against real Linux kernel `nfsd` and Samba 4.19,
  [`devtools/verify_network_fs.py`](../devtools/verify_network_fs.py) verifies five live
  mounts with distinct kernel superblocks:
  - **Default-option NFSv4.2** across two client caches (`nosharecache`; one host, so
    the server sees a single NFSv4 client; default `acdirmin`/`acregmin` — *not*
    `noac`): negative broken-lock probe, multi-process `CLOCK_MONOTONIC` overlap oracle
    (`160/160` holds, `0` overlaps), `SIGKILL` crash-recovery stress (`350+` holds,
    `45+` kills, `0` overlaps, ~7–8 ms recovery), non-local Q3 / foreign-sibling Q5 /
    operator-release invariants (~6.8 ms uncontended cycle), and the targeted lock
    pytest suite on live NFSv4.2 (`215` passed, `5` local-only skipped, `0` failed).
  - **Default-option NFSv4.1** (offered by AWS EFS, Azure Files, and GCP Filestore)
    across two client caches on one host: overlap oracle (`160/160` holds, `0`
    overlaps), `SIGKILL` stress (`590` holds, `49` kills, `0` overlaps, ~4 ms recovery),
    and invariants. This tests the protocol version on Linux `nfsd`, not those services.
  - **Stale-cache search** on NFSv4.2, NFSv4.1, and NFSv3
    ([`devtools/netfs/stale_cache_fuzz.py`](../devtools/netfs/stale_cache_fuzz.py)): one
    lock operation at a time through either mount, with process deaths at each stage,
    for 60 s each (39,697 steps on 2026-12-23, none stalled).
  - **Default-option NFSv3** across two independent client caches (`nosharecache`):
    overlap oracle (`160/160` holds, `0` overlaps), `SIGKILL` stress (`460+` holds,
    `45+` kills, `0` overlaps, ~7 ms recovery), and invariants (~5.7 ms uncontended
    cycle).
  - **Default-option SMB 3.0** across two independent client sessions (`nosharesock`,
    `vers=3.0`, `cache=strict`, `actimeo=1`, `closetimeo=1`): overlap oracle (`160/160`
    holds, `0` overlaps), `SIGKILL` stress (`110+` holds, `45+` kills, `0`
    overlaps), and invariants (~10.4 ms uncontended cycle).
  - **SMB 3.0 with `noserverino`** (synthetic client-side inode numbers): overlap oracle
    (`100/100` holds, `0` overlaps), `SIGKILL` stress (`220+` holds, `30+` kills, `0`
    overlaps), and invariants (~10.0 ms uncontended cycle).
- **Local disk formats (`verify-network-fs.yml`, `devtools/netfs/loopback.sh disks`):**
  btrfs, xfs, vfat, exfat, tmpfs, and overlayfs on Linux each pass the overlap oracle
  and the `SIGKILL` stress with `0` overlaps.
  The lock pytest suite also passes on all but vfat and exfat, which lack the symlinks,
  modes, and FIFOs it needs.
  vfat, exfat, and overlayfs are not on the verified-local list, so a lock whose holder
  died in an earlier boot needs an operator release there.
- **Linux SMB client bugs (2026-12-24, commit `8db086a`, Linux 7.0 virtual machine,
  Samba 4.19 on loopback; not CI):** `SIGKILL` stress on three mounts: 707 kills in 12
  rounds, no lock left blocked.
  A dead holder with six waiters: 30 of 30 waiters got the lock.
  A leaked server handle: released after 36 s, and all six waiters got the lock.
  A phantom `.locktmp/`: recovered 3 of 3 times; without the recovery, 0 of 3.
  CI runners have not shown either bug so far.
  Windows Server, Azure Files, and SMB between separate machines are not tested.
- **Separate machines (`devtools/netfs/multihost_lab.py`, 2026-12-24, commit `8db086a`,
  Linux 7.0 virtual machines; not yet run on a CI runner):** An NFS server and two
  clients.
  All scenarios passed: contention with process deaths on NFSv4.2, NFSv4.1, NFSv3, and
  9p; live and dead remote holders; client power loss; server restart; network
  partition; and cold-booted clones on NFSv4.2 and 9p. Clones restored from one memory
  snapshot still need unique machine IDs, as described above.
- **Manual btrfs and xfs pass (2026-12-23, kernel 6.18; not CI):** On loop mounts of
  each, the lock pytest suite passed (260 passed, 6 skipped) and `verify_network_fs.py`
  found `0` overlaps (btrfs 316 holds, 31 kills; xfs 343 holds, 31 kills).
- **Manual stale-cache search on real NFSv4.2 (2026-12-23, Linux 7.0 virtual machine;
  not CI):** Two mounts of one export on one host, one lock operation at a time, with
  process deaths at each stage.
  Without the stale-view recovery, acquire stalled within about ten operations; with it,
  1,869 operations completed.
- **Manual single-host Linux pass (2026-12-23, commit `06f24ee`, kernel 6.18, x86_64,
  Python 3.13; not CI):** Run on local and FUSE mounts only; no cloud or multi-host
  network drive was available.
  - **ext4, tmpfs, and overlayfs:** `SIGKILL` contention with 8 processes and with 4
    processes × 4 threads, checked by both a non-blocking kernel `flock` witness and a
    `CLOCK_MONOTONIC` overlap oracle: 26,401 holds, 1,374 kills, `0` violations.
  - **ext4 power cut** (`EXT4_IOC_SHUTDOWN` without a journal flush, then remount): with
    `fsync=True`, no zero-byte or partial owner record in 80 locks; with `fsync=False`,
    all 40 locks cut 2.5 s after acquisition kept a zero-byte owner record.
  - **FUSE:** `bindfs` (one mount) passed `verify_network_fs.py` (`0` overlaps) and the
    full lock pytest suite.
    `sshfs` (two mounts of one local directory over a local OpenSSH SFTP pipe) passed
    `verify_network_fs.py` in that narrow same-user `posix-rename@openssh.com` setup,
    but failed the lock pytest suite on SFTP v3 semantics (`EPERM` errno collapse,
    forged `ctime`, server `umask`, missing `mkfifo`, `EBADMSG` on long names) and is
    explicitly **unsupported** (see [Operational Boundaries](#operational-boundaries)).
- **Outside single-host CI:** Independent multi-host cloud and LAN mounts (such as AWS
  EFS, GCP Filestore, Azure Files, or multi-machine SMB servers) and non-Linux SMB
  clients (macOS/Windows clients writing AppleDouble `._*` sidecars on xattr-less
  shares) cannot be exercised on a single loopback runner; those environments rely on
  the protocol invariants above, fault-injection coverage, and external multi-host
  verification runs.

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
    fsync: bool = True,
) -> Generator[MkdirLock, None, None]: ...

def acquire_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_S,
    poll_interval: float = DEFAULT_LOCK_POLL_INTERVAL_S,
    reclaim_dead: bool = True,
    make_parents: bool = False,
    fsync: bool = True,
) -> MkdirLock: ...

def release_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    token: str,
) -> bool: ...

class MkdirLock:
    lock_path: Path
    token: str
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

* * *

# Appendix: Implementing `mkdir_lock/v1.0` in Rust

> **Non-Normative:** Notes for a wire-interoperable Rust crate implementing Part 2 so
> Rust and Python (`strif`) processes can share the same lock directories safely on
> Linux, macOS, Windows, NFS, and SMB.

Part 2 is language-neutral: no `v1.0` wire-format changes are required for a Rust port.
A self-contained crate needs only two OS-binding crates (`libc` on Unix and a narrow
feature set of `windows-sys` on Windows) with zero transitive dependencies (or
optionally `serde_json` and `getrandom`).

## Critical Rust Standard-Library Syscall Traps

Audited against Rust’s `library/std/src/sys/fs/{windows,unix}.rs` (`rustc 1.100.1`),
three `std::fs` defaults diverge silently from `mkdir_lock/v1.0` requirements and MUST
be bypassed with direct OS calls:

1. **Do NOT use `std::fs::rename` on Windows (`sys/fs/windows.rs`):** Python’s
   `os.rename` calls `MoveFileExW(src, dst, 0)` (no replace flag).
   Rust’s `std::fs::rename` calls `MoveFileExW(..., MOVEFILE_REPLACE_EXISTING)` and, on
   `ERROR_ACCESS_DENIED`, falls back to `SetFileInformationByHandle(FileRenameInfoEx)`
   with `FILE_RENAME_FLAG_REPLACE_IF_EXISTS | FILE_RENAME_FLAG_POSIX_SEMANTICS`. That
   fallback can silently overwrite an existing directory symlink or NTFS junction at
   `<lock>` instead of failing, and lets file-to-file retire renames overwrite an
   existing destination.
   Call Win32 `MoveFileExW(src, dst, 0)` directly on Windows for all three protocol
   renames (`stage -> lock`, `owner -> retire`, `stage -> clean`). (On Unix,
   `std::fs::rename` calls plain `libc::rename`.)
2. **Do NOT use `std::fs::File::sync_all()` or `sync_data()` on macOS
   (`sys/fs/unix.rs`):** On Apple targets, both methods invoke `fcntl(fd, F_FULLFSYNC)`
   rather than `fsync(2)`. `F_FULLFSYNC` costs ~10–40 ms per call on APFS and returns
   `ENOTSUP`/`ENOTTY` on some external and network mounts.
   Call `libc::fsync(fd)` directly on Unix (suppressing only `EINVAL`, `ENOTSUP`,
   `EOPNOTSUPP`, and `ENOSYS`). On Windows, `File::sync_all()` maps directly to
   `FlushFileBuffers` and is safe.
3. **Do NOT rely on `File::drop` when closing staged `owner-<token>.json` on Unix NFS:**
   On NFS close-to-open cache coherence, `close(2)` flushes dirty pages and can return
   `ENOSPC`, `EDQUOT`, or `EIO`. `File::drop` ignores `close(2)` errors.
   Transfer ownership via `into_raw_fd()`, call `libc::fsync(fd)` when `fsync` is
   enabled, and explicitly check `libc::close(fd) == 0` once (never double-closing on
   error).

## Platform, Drop, Fork, and Async Notes

- **Windows `OpenOptions` and long paths (`\\?\`):** Rust’s `std::fs::OpenOptions`
  already defaults to `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` and
  supports `OpenOptionsExt::custom_flags(FILE_FLAG_OPEN_REPARSE_POINT |
  FILE_FLAG_BACKUP_SEMANTICS)` plus `GetFileInformationByHandle` on `as_raw_handle()`.
  Because `.<name>.locktmp/stage-<token>/owner-<token>.json` adds ~100+ characters below
  `<parent>`, normalizing long Windows paths to `\\?\` verbatim paths (as in
  `astral-sh/uv` PR `#21627`) avoids legacy `MAX_PATH` (260) failures.
- **No-follow `utimensat` and Linux `statfs` + `mnt_id`:** Use
  `libc::utimensat(AT_FDCWD, c_path, ptr::null(), AT_SYMLINK_NOFOLLOW)` for stale-cache
  timestamp refreshes on Linux NFSv4.2 without opening directory fds.
  Cast `statfs.f_type as u64 & 0xFFFF_FFFF` (handling signed/unsigned `f_type`
  differences across Linux ABIs/musl), open with `O_PATH | O_CLOEXEC`, read `mnt_id`
  from `/proc/self/fdinfo/<fd>`, and match against `/proc/self/mountinfo` splitting
  strictly on `b'\n'`.
- **Drop and unwinding safety:** Never panic inside `Drop` (panicking during unwind
  aborts the process).
  Expose consuming `MkdirLock::release(self) -> Result<bool, ...>`, a closure helper
  `with_mkdir_lock(path, opts, |lock| ...)` matching Python’s context manager
  (`LockLostError` on normal return; preserving body errors/panics on failure), and a
  best-effort non-panicking `Drop`.
- **Fork safety (`pthread_atfork`):** Register one `pthread_atfork` child handler via
  `std::sync::Once` that performs *only* an async-signal-safe
  `FORK_GEN.fetch_add(1, Ordering::Release)`—never lock a `Mutex` or allocate inside the
  child handler. Key process-local caches and release-lock tables by `(fork_gen, pid)`
  and replace stale entries lazily after fork.
- **Async runtimes:** If wrapping `mkdir_lock` for `tokio` or another async runtime, do
  not sleep inside `spawn_blocking` across the retry loop (which risks blocking-pool
  starvation under high contention, as seen in
  [`astral-sh/uv#22348`](https://github.com/astral-sh/uv/issues/22348)); run short
  single-attempt filesystem steps and sleep on the async timer between polls.

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
