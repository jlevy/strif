# Cross-Platform File Locking and Filesystem Concurrency

This document is the design reference and primary-source research backing
[`strif.mkdir_lock`](../src/strif/mkdir_lock.py) (and
[`strif._liveness`](../src/strif/_liveness.py)). It explains why a `flock`-free
filesystem mutex is often preferable even for “local” tools, how OS advisory locks fail
or wedge across threads and network mounts, how `strif.mkdir_lock` compares with Git’s
lockfile protocol, and which invariants must hold for safe cross-platform coordination.

## Why a `flock`-Free Filesystem Lock Is Often Preferable

Engineers frequently reach for `flock(2)`, `fcntl(F_SETLK)`, `lockf(3)`, Windows
`LockFileEx`, or wrappers such as `filelock` and `portalocker` whenever multiple
processes share a directory.
On a single workstation those primitives look simple and fast, then fail silently, break
across threads, or hang indefinitely when the same tool runs in containers, over NFS
home directories, on cloud POSIX filestores (AWS EFS, GCP Filestore), or on SMB shares.

The problem is not only that kernel advisory locks are unsupported on some mounts.
Worse, they **degrade silently to host-local locks, wedge into unrecoverable kernel
state, hang indefinitely, or drop locks mid-flight**:

- **Linux NFS directory file descriptors degrade silently to host-local locks:**
  `nfs_dir_operations` (`fs/nfs/dir.c`) defines neither `.flock` nor `.lock`. In
  `SYSCALL_DEFINE2(flock)` (`fs/locks.c`), an `O_RDONLY` directory fd passes the VFS
  mode check, finds `f_op->flock == NULL`, and silently falls back to local VFS locking
  (`locks_lock_file_wait()`). No RPC reaches the NFS server on either NFSv3 or NFSv4.
  Two hosts calling `flock(LOCK_EX)` on the same shared directory enter the critical
  section simultaneously without error.
- **Linux NFS regular-file traps and mount-option degradation:** Since Linux 2.6.12,
  `nfs_file_operations` (`fs/nfs/file.c`) emulates `flock` using whole-file byte-range
  locks on the server, so `flock` and `fcntl` interact on NFS even though they are
  independent on local Linux.
  On **NFSv4**, `nfs4_proc_lock` (`fs/nfs/nfs4proc.c`, commit `55725513`) enforces
  `FMODE_WRITE` for `F_WRLCK`, returning `-EBADF` for `flock(LOCK_EX)` on an `O_RDONLY`
  regular file. On **NFSv3**, `nfs3_proc_lock` (`fs/nfs/nfs3proc.c`) delegates to
  `nlmclnt_proc` (`fs/lockd/clntproc.c`), where Linux `nfsd`’s `nlm_fopen`
  (`fs/nfsd/lockd.c`, `fs/lockd/svcsubs.c`) checks server-side write permission and maps
  open errors to `-ENOLCK` or `-ESTALE`. Mounting with `nolock` or
  `local_lock=flock`/`all` sets `NFS_MOUNT_LOCAL_FLOCK` (`fs/nfs/file.c`) and silently
  turns `flock` into a host-local lock.
  (Note one distinction: `flock` on Linux NFS does *not* suffer from POSIX `fcntl`’s
  close-any-fd bug because `flock_make_lock` tracks `FL_FLOCK` under `ctx->flc_flock`
  keyed on `struct file *`, while `locks_remove_posix` checks only `ctx->flc_posix`.)
- **NFSv3 NLM (`lockd`/`statd`) wedged locks and kernel hangs:** NFSv3 locking relies on
  the stateful sideband Network Lock Manager (NLM) protocol.
  The server’s NLM grace period (`fs/lockd/svclock.c`) covers *server* restarts so live
  clients can reclaim locks.
  If an NFSv3 *client* hard-crashes without rebooting and sending an NSM (`statd`)
  notification—for example an ephemeral container, spot VM, or decommissioned host—its
  server-side NLM locks **wedge indefinitely** until that client reboots or an
  administrator clears them manually.
  Blocked or firewalled NLM/statd ports also cause blocking `flock`/`fcntl` calls to
  hang indefinitely in uninterruptible kernel waits.
- **NFSv4 lease-expiry stalls and mid-flight lock revocation:** NFSv4 replaces sideband
  NLM with server-managed leases that expire when a dead client stops renewing
  (`fs/nfs/nfs4state.c`), avoiding permanent dead-client orphans.
  However, network partitions or state-recovery stalls still hang callers or cause the
  server to revoke held locks mid-operation, surfacing later as `EIO`/`EBADF` or
  permitting a second writer to proceed if the displaced holder is not fenced.
- **Object-store FUSE mounts (`gcsfuse`) silently downgrade locks to host-local:**
  `gcsfuse` mounts through `jacobsa/fuse` (`cmd/mount.go`, `jacobsa/fuse/connection.go`)
  without negotiating `FUSE_FLOCK_LOCKS` or `FUSE_POSIX_LOCKS`. Linux `fs/fuse/inode.c`
  therefore sets `fc->no_lock = 1` and `fc->no_flock = 1`, and `fs/fuse/file.c` services
  both `flock` and `fcntl` purely inside the local kernel VFS with zero calls to GCS.
  Using non-blocking `flock(LOCK_EX | LOCK_NB)` as a liveness probe before a staging
  sweeper recursively deletes directories turns any host-local degradation (`nolock`,
  directory fd, or FUSE mount) into active destruction of live data.
- **POSIX `fcntl(F_SETLK)` and `lockf(3)` break across threads:** POSIX byte-range locks
  are process-scoped on every POSIX filesystem.
  Two threads or two independent `open()` calls in the same process do not exclude each
  other, and calling `close()` on *any* file descriptor referring to the same inode in
  another thread releases **all** `fcntl`/`lockf` locks held by the process
  (`fs/locks.c`). `F_OFD_SETLK` (open file description locks, standardized in
  POSIX.1-2024) fixes process-scoping on Linux, macOS (XNU), illumos, and NetBSD, but is
  unavailable on Windows and some BSDs (such as FreeBSD) and retains kernel locks’
  network-mount and unlink-race hazards.
- **Local-disk and Windows traps:** Even on confirmed local disks, kernel locks fail
  when callers place lock files under `$TMPDIR` (which differs across macOS
  `/var/folders` users, systemd `PrivateTmp` units, and containers), or when a cleaner
  such as `/tmp` or `/var/tmp` `tmpwatch` unlinks a lock file while waiters are
  queued—admitting two concurrent `flock` holders on separate inodes unless every
  acquirer re-verifies `fstat(fd) == lstat(path)` after locking.
  On Windows and SMB, mandatory byte-range locking (`LockFileEx` / `msvcrt.locking`)
  carries different file-sharing and rename rules where open handles lacking
  `FILE_SHARE_DELETE` (including Python’s default `open()`) cause sharing-violation
  failures (`EPERM`, `EACCES`, `EBUSY`) or stalls across concurrent readers and writers.

Because “local” scripts routinely end up running against NFS home directories, SMB
shares, or bind mounts, defaulting to a tested, zero-dependency `mkdir`-based lock
avoids the local-to-shared failure trap altogether.
On local disks, `strif.mkdir_lock` acquires and releases in under a millisecond with
automatic scoped dead-PID recovery; on NFS and SMB, it uses the same atomic namespace
operations without invoking kernel `lockd`.

## Comparison with Git’s Lockfile Mechanism

Git’s lockfile protocol (verified against `git/git` `lockfile.h`, `lockfile.c`, and
`tempfile.c`) shares the same core philosophy as `strif.mkdir_lock`:

- **Both deliberately reject `flock`/`fcntl`/`LockFileEx`.** Both use visible,
  crash-inspectable filesystem paths that work consistently across local POSIX disks,
  Windows, NFSv3/v4, and SMB without kernel NLM/lockd wedged state.
- **Neither breaks locks on elapsed age alone.** Both refuse to evict a live holder
  paused by laptop sleep, `SIGSTOP`, garbage collection, or an NFS stall.

The technical difference lies in **scope and crash recovery**:

| Aspect | Git Lockfiles (`lockfile.h` / `lockfile.c` / `tempfile.c`) | `strif.mkdir_lock` |
| --- | --- | --- |
| **Underlying primitive** | Regular file created via `open(..., O_RDWR \| O_CREAT \| O_EXCL \| O_CLOEXEC, mode)` (`repo_create_tempfile_mode`), retrying `EEXIST` with jittered quadratic backoff (`lock_file_timeout`). | Pre-populated staging directory containing `owner.json`, published in one atomic `os.rename(stage_dir, lock_path)` syscall. |
| **What it protects** | Updating a **single target file**: Git writes new contents directly into `<target>.lock` and commits and unlocks atomically via `rename("<target>.lock", "<target>")` (`commit_lock_file`). Readers stay unblocked. | **Arbitrary multi-file critical sections** (or read-modify-write sequences paired with `atomic_write_text()` / `atomic_output_file()`), separate from target data paths. |
| **Owner metadata** | None by default. Optional `core.lockfilePid` writes a sibling `<target>~pid.lock` sidecar (`LOCK_PID_INFIX "~pid"`, valid on Windows and forbidden in Git refnames) strictly for diagnostic hints in `unable_to_lock_message()`. | Always born non-empty with atomic `owner.json` v2 inside `lock_path`, recording `(lock_name, token, host, boot_id, pidns, pid, create_time, start_ticks, acquired_at)`. |
| **Crash cleanup** | `atexit(3)` and signal handlers (`tempfile.c`, gated on `p->owner == getpid()` so forked children never delete parent locks). **Zero automatic stale-lock breaking** after `SIGKILL` or power loss—operators inspect and remove `<target>.lock`. | **Fail-closed scoped dead-owner recovery** by default (`reclaim_dead=True`): quarantines strictly proven-dead local holders via `.stale-<token>` tombstones and `.reclaiming-<24hex>` hazard guards, while never evicting live, remote, or ambiguous owners. Pass `reclaim_dead=False` for Git-style operator-only mode. |

## Choose the Right Concurrency Tier First

Before introducing any filesystem mutex, pick the simplest tier that satisfies the
workload’s invariants:

1. **Tier 0: Eliminate the lock**
   - **Single writer process:** route mutations through one owner daemon or queue.
   - **One file per key:** stage in the destination directory and publish via
     `os.replace()` (`strif.atomic_write_text()` / `strif.atomic_output_file()`). Safe
     without a mutex when each key has one owner, writes are idempotent, or
     last-write-wins is valid.
     Note that NFS readers on other clients can observe `ESTALE` or `ENOENT` across
     replacement and should retry, while Windows writers targeting files held open
     without `FILE_SHARE_DELETE` hit `EPERM`/`EACCES`/`EBUSY` and need bounded retries.
   - **Write-once or content-addressed artifacts:** commit with an atomic no-replace
     primitive (`renameat2(RENAME_NOREPLACE)` on Linux, `renameatx_np(RENAME_EXCL)` on
     macOS, or `link(2)` followed by `unlink(temp)` fallback on POSIX/NFS, noting that a
     crash before `unlink` leaves a residual hard link).
   - **Create-only generation files:** implement lock-free read-modify-write by
     committing `key/000123` with a no-replace primitive; losers re-read the winning
     generation and retry.
   - **Per-writer append logs:** give each writer its own append file and merge on read.
     Do not append concurrently from multiple NFS clients to one shared file with
     `O_APPEND`: NFS has no wire-level append RPC, so Linux `nfs_file_write`
     (`fs/nfs/file.c`) revalidates `i_size` and sends a `WRITE` RPC at that explicit
     byte offset, allowing concurrent clients to **overwrite** each other’s bytes.
   - **Lock-free readers over locked writers:** pair a writer mutex with an atomically
     replaced persistent seqlock epoch file (`active:<id>` before mutations,
     `quiescent:<id>` after mutations before unlock).
     Readers confirm the lock is absent and observe the same `quiescent:<id>` before and
     after reading a candidate snapshot, retrying with a bound on contention so
     read-only views never take the writer lock.
   - **High-frequency single-host state:** use a single-writer daemon or a host-local
     SQLite database rather than polling filesystem locks.
   - *(General rule for read-modify-write paths: treat only `ENOENT` as absent prior
     state; catching broader exceptions turns transient I/O or permission errors into
     silent overwrites with defaults.)*
2. **Tier 1: Portable filesystem mutex (`strif.mkdir_lock`)**
   - Default whenever multiple processes or hosts need mutual exclusion over files on a
     local POSIX disk, Windows NTFS, NFSv3/v4, or SMB mount.
   - Never hand-roll stale-lock recovery from prose (naive `rmdir` and age-based
     eviction admit two-holder ABA races and evict live paused holders).
3. **Tier 2: Database or object-store CAS**
   - Required for high-frequency multi-host writes, object storage (including
     object-store FUSE mounts), or distributed timed leases: use a server transactional
     database or native object-store conditional writes (`ifGenerationMatch` on GCS,
     `If-None-Match` on S3).
4. **Discouraged exception: Auditing a legacy single-host kernel lock**
   - Only retain `flock`/`LockFileEx`/`F_OFD_SETLK` where a daemon, SQLite, or
     `mkdir_lock` cannot meet a measured requirement *and* all five preconditions hold:
     1. Every contender is proven single-host on one fixed local path (never `$TMPDIR`,
        never a network or FUSE mount).
     2. The target is a dedicated writable regular file (never a directory fd or a
        renamed data file).
     3. Each contender opens its own fd and uses `flock`, `LockFileEx`, or `F_OFD_SETLK`
        (never `fcntl(F_SETLK)` or `lockf(3)` in a multi-threaded process).
     4. Every acquisition re-verifies `fstat(fd) == lstat(path)` after acquiring the
        lock.
     5. No sweeper probes the lock non-blockingly before recursive deletion.

## Architecture and Protocol Invariants of `strif.mkdir_lock`

Directory creation (`mkdir(2)`) and non-empty directory `rename(2)` are server-atomic
across macOS, Linux, Windows NTFS (`MoveFileExW` without replace), SMB, and NFSv3/NFSv4,
and exclude threads within one process without requiring a separate `threading.Lock`.
Portable lock protocols avoid `link(2)` because hard links are unsupported on FAT/exFAT,
some SMB shares, and `gcsfuse` (`ENOSYS`).

### On-Disk Layout and Owner Schema

For a lock at `<parent>/<name>`, `strif.mkdir_lock` uses sibling hidden sidecars in
`<parent>` (same filesystem mount) and one exclusive metadata file inside the lock
directory:

- **`<name>/owner.json`** (`LOCK_OWNER_FILE_NAME`): JSON owner record (`version: 2`,
  `<= 64 KiB`) containing `version`, `lock_name`, `token` (24-hex random nonce), `host`,
  `boot_id`, `pidns`, `pid`, `create_time`, `start_ticks`, and `acquired_at` (UTC ISO
  8601).
- **`.<name>.stage-<24hex>/`**: temporary staging directory containing `owner.json`
  before atomic publication into `<name>`.
- **`.<name>.cleanup-<24hex>/`**: private detached directory used for live self-release
  and detach-first sidecar pruning; removed immediately.
- **`.<name>.stale-<token>/`**: non-empty tombstone holding a quarantined dead lock
  (retained for `max(300s, timeout + 300s)` so delayed reclaimers collide atomically).
- **`.<name>.reclaiming-<24hex>`**: regular-file hazard pointer
  (`kind: "reclaim_guard"`, `version: 2`, `lock_name`, `target_token`, plus reclaimer
  process identity) protecting `.<name>.stale-<token>` while a reclaimer or pruner is
  active.

### Core Protocol Invariants

1. **Path anchoring without symlink resolution:** At acquisition time, relative paths
   are anchored against `os.getcwd()` without resolving a final symlink so `os.chdir()`
   inside a critical section cannot strand the lock and a planted symlink at `lock_path`
   is detected and refused rather than followed.
2. **One-syscall staged directory rename and interrupt safety:** `acquire_mkdir_lock()`
   creates `.<name>.stage-<token>/owner.json` (detaching the file descriptor before
   `os.close()` so an NFS flush error on close is never masked by a second `os.close()`)
   and publishes via `os.rename(stage_dir, lock_path)`.
   - On POSIX, NFSv3/v4, SMB, and Windows NTFS, renaming a non-empty directory onto an
     existing non-empty directory fails atomically (`ENOTEMPTY`/`EEXIST`), and renaming
     onto a regular file or symlink fails (`ENOTDIR` on POSIX; `FileExistsError` /
     `PermissionError` inspected via `lstat` on Windows, raising `NotADirectoryError`
     immediately).
   - Every held lock is born non-empty with valid `owner.json`, eliminating the classic
     two-step `mkdir` empty-directory creation window.
   - Ownership-aware `BaseException` cleanup spans `os.rename()` through handle handoff,
     releasing only a proven matching `(token, dev, ino)` so a `KeyboardInterrupt` or
     signal arriving right after kernel commit does not leave a live-owned lock
     stranded.
   - **Lost NFSv3 `RENAME` reply recovery:** Under RFC 1813 §3.3.14 / §4.3, if an NFSv3
     server commits `RENAME` and the reply is lost, a client retransmission that misses
     the server’s duplicate-request cache receives `ENOENT`. On `FileNotFoundError` when
     `stage_dir` no longer exists, `acquire_mkdir_lock()` inspects
     `lock_path/owner.json` and recovers the lease if both `token` and `(dev, ino)`
     match its own stage.
3. **Adversarial target and I/O hardening:**
   - POSIX inspection opens `lock_path` with
     `O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC`, verifies `st_nlink > 0` and
     `(dev, ino)` against live `lstat`, and opens `owner.json` and `.reclaiming-*`
     guards with `O_NONBLOCK` before checking `S_ISREG` so a planted FIFO never hangs
     even a `timeout=0` caller.
   - Windows inspection checks `stat.S_ISLNK`, `st_reparse_tag != 0`, and
     `FILE_ATTRIBUTE_REPARSE_POINT` so NTFS directory junctions and reparse points
     (where `S_ISLNK` is `False`) are rejected immediately with `NotADirectoryError`
     rather than traversed or deleted.
   - JSON parsing enforces a 64 KiB read cap, strict token regex
     (`^[A-Za-z0-9_-]{1,64}$`), and `UnicodeDecodeError` / `ValueError` /
     `RecursionError` / `OverflowError` guards so malformed or oversized files fail
     closed.
   - Windows transient `PermissionError` (NTFS delete-pending / AV scanner windows) uses
     a bounded 1-second retry (`_WIN_RETRY_S = 1.0`) with ownership re-verification
     inside the retry loop; all other unrecoverable errors (`EACCES`, `EROFS`, `ENOSPC`)
     fail loud immediately.
4. **Clean live self-release versus quarantined dead-owner recovery:**
   - **Self-release:** When `release_mkdir_lock()` verifies that `lock_path` belongs to
     the current live process (matching `token`, `(dev, ino)`, and current process
     identity), it renames `lock_path` directly to a private `.<name>.cleanup-<24hex>`
     sidecar and removes it immediately.
     Because `self_release < process_exit < probe_dead` on the same kernel VFS, normal
     acquire/release cycles leave **zero** `.stale-*` tombstones.
     Concurrent in-process releases for the same canonical path serialize on a
     reference-counted `threading.Lock`.
   - **Dead-owner quarantine (`reclaim_dead=True`):** Never unlinks `owner.json` or
     calls `rmdir(lock_path)` in place (which causes two-holder ABA races when two
     waiters race to reclaim the same dead lock).
     Instead, a reclaimer publishes a `.<name>.reclaiming-<24hex>` hazard-pointer file
     naming the dead `target_token`, re-inspects `lock_path` (`token`, `dev`, `ino`),
     refreshes `lock_path`’s `mtime` *before* renaming (so a dead lock that sat idle
     longer than retention is never born expired into `.stale-<token>`), renames
     `lock_path` atomically to `.<name>.stale-<token>`, and removes its `.reclaiming-*`
     guard. If a second delayed waiter captured the same dead token `T` and races to
     rename after a successor `S` has already taken `lock_path`,
     `os.rename(lock_path, .stale-T)` fails atomically against the non-empty `.stale-T`
     tombstone (`ENOTEMPTY`/`EEXIST`), leaving `S` undisturbed.
   - **Non-self explicit release:** Uses the same hazard-pointer and `.stale-<token>`
     quarantine path, removing the tombstone immediately only when no other active or
     unknown `.reclaiming-*` guard protects that token.
5. **Safe sidecar verification and hazard-protected pruning:**
   - **Strict pre-mutation verification:** Sidecar pruning matches exact regex patterns,
     verifies the directory contains *only* `owner.json` (or is an empty stage/cleanup
     directory), checks `version == 2`, `lock_name`, and matching suffix `token`, and
     skips unrelated directories, multi-file directories, symlinks, and sibling live
     locks untouched.
   - **Atomic detach-first pruning:** Expired `.stage-*` and `.stale-*` directories are
     renamed to a unique `.cleanup-<24hex>` directory *before* unlinking `owner.json`.
     Unlinking `owner.json` in place inside `.stage-*` would let a paused waiter rename
     an empty staging directory into `lock_path`, which POSIX `rename` would then let a
     second acquirer silently overwrite.
   - **Mixed-timeout and concurrent-pruner hazard protection:** A caller with
     `timeout=0` cannot prune `.stale-<token>` while a `timeout=600` or OS-paused
     reclaimer holds a live (or unknown/unreadable) `.reclaiming-<24hex>` guard for that
     token. Pruners themselves publish a temporary `.reclaiming-<24hex>` guard and
     re-scan before detaching `.stale-<token>`, eliminating concurrent pruner versus
     reclaimer races. Any unreadable, non-regular, or malformed guard fails closed
     (blocking `.stale-*` pruning and staying intact); guards are unlinked only when
     their owning process is strictly proven dead.

### Pure-Stdlib 3-OS Scoped Process Liveness

Matching only `host == hostname()` and `kill(pid, 0) == ESRCH` is unsafe: containers
sharing a mount and hostname (`--uts=host` or fixed Compose hostnames), WSL alongside
Windows on one checkout, or cloned VMs run distinct PID namespaces under the same
hostname, causing false evictions of live holders.
Without boot ID and process start time, PID reuse can also wedge or misclassify
ownership.

`strif._liveness` determines whether a recorded owner is alive (`True`), strictly proven
dead (`False`), or unknown (`None`, fail-closed) using only the Python standard library
with **lazy `ctypes` loading** (so `import strif` and core acquire/release succeed even
on minimal builds without `_ctypes`):

- **Linux:** Reads `/proc/sys/kernel/random/boot_id` and `/proc/self/ns/pid`, then
  parses `/proc/<pid>/stat` for zombie/dead state (`Z`, `X`, `x`) and raw monotonic
  kernel `start_ticks` (immune to NTP wall-clock `btime` steps that would otherwise
  cause false PID-reuse mismatches).
  - *Dual-missing `pidns` fails closed:* If either the recorded or local Linux `pidns`
    is `None`, liveness returns `None` (never treating `None == None` as the same PID
    namespace across containers with unreadable `/proc/self/ns/pid`).
  - *`/proc` `hidepid=2` safety:* Because `/proc/<pid>/stat` returns `ENOENT` for other
    users’ live processes on `hidepid=2` / `ProtectProc=invisible` mounts, `ENOENT`
    falls through to `os.kill(pid, 0)`, where `EPERM` proves a live process and only
    `ESRCH` proves absence.
- **macOS:** Loads an isolated `ctypes.CDLL(None, use_errno=True)` handle to query
  `sysctlbyname("kern.bootsessionuuid")` (falling back to `kern.boottime` with ±5s
  comparison tolerance) and `proc_pidinfo(pid, PROC_PIDTBSDINFO=3, ...)` into the
  136-byte `struct proc_bsdinfo` (same layout on arm64 and x86_64: `pbi_status` at byte
  4 with `SZOMB = 5`, `pbi_start_tvsec`/`pbi_start_tvusec` at bytes 120–135).
- **Windows:** Loads an isolated typed 64-bit
  `ctypes.WinDLL("kernel32", use_last_error=True)` handle to compute boot epoch via
  `GetTickCount64()` and inspect processes via
  `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` → `GetExitCodeProcess`
  (`STILL_ACTIVE = 259`) → `GetProcessTimes` → `CloseHandle`.
  - *Why Python `os.kill(pid, 0)` is never called on Windows:* Unlike Node.js’s `libuv`
    (`src/win/process.c`, where `uv__kill(pid, 0)` is a non-destructive health check),
    CPython’s `Modules/posixmodule.c` checks
    `sig == CTRL_C_EVENT || sig == CTRL_BREAK_EVENT` before `TerminateProcess`, and
    `signal.CTRL_C_EVENT == 0`. Calling `os.kill(pid, 0)` on Windows invokes
    `GenerateConsoleCtrlEvent(CTRL_C_EVENT, pid)` and sends Ctrl+C to a console process
    group instead of probing liveness.

Any remote host, different boot ID, different or unreadable Linux PID namespace, missing
`ctypes`, `EPERM`, or malformed record fails closed (`None`), never evicting the holder.
When `acquire_mkdir_lock()` times out, `LockTimeoutError` (a `RuntimeError` subclass,
distinct from `OSError` so filesystem handlers never swallow it accidentally) reports
the lock path, holder `pid`, `host`, `token`, and observed `age`, reminding the operator
to confirm the holder is inactive before manually removing the lock directory.

## Operational Boundaries and Non-Goals

- **Exclusive ownership of `lock_path` and `owner.json`:** POSIX
  `rename(non_empty_dir, existing_empty_dir)` silently overwrites an *empty* directory,
  whereas renaming onto a *non-empty* directory fails atomically (`ENOTEMPTY`/`EEXIST`).
  Never share `lock_path` with legacy bare-`mkdir` callers, never create an empty
  directory at `lock_path`, never delete `owner.json`, and never store other files
  inside `lock_path`.
- **Not for object-store FUSE mounts (`gcsfuse`, `s3fs`, `rclone mount`):** Object-store
  FUSE layers do not implement POSIX directory locking semantics.
  On `gcsfuse` (verified against `GoogleCloudPlatform/gcsfuse` and `jacobsa/fuse`),
  `flock`/`fcntl` are silently host-local (`no_flock=1`, `no_lock=1`), hard links return
  `ENOSYS`, `rmdir` is non-atomic (list prefix then delete placeholder), stat/type
  caches default on (60s TTL, 5s negative cache), directory `mtime` is untracked,
  flat-bucket directory `rename` is disabled by default, hierarchical-namespace
  directory rename onto an empty target uses a non-atomic two-step `DeleteChildDir`
  followed by `RenameFolder`, and concurrent cross-mount object flushes fail with `ESTALE`. Use a
  real POSIX shared filesystem or database for active mutable coordination and explicit
  verified sync to object storage for archives.
- **SQLite on NFS and SMB:** SQLite relies on POSIX byte-range locking (and WAL
  shared-memory files), which stalls or corrupts on NFS and SMB. Keep mutable SQLite
  databases and derived query indexes in host-local storage.
  Opening a read-only SQLite snapshot on a shared mount with
  `file:<path>?mode=ro&immutable=1` (`uri=True` in Python) disables *all* locking and
  change detection: per the SQLite URI specification, use `immutable=1` **only** on
  strictly write-once snapshot files (for example content-addressed or versioned paths)
  that are never modified in place, or readers risk wrong query results or
  `SQLITE_CORRUPT`.
- **Timed leases are not mutexes:** Any lock broken on elapsed time can admit two
  concurrent holders (for example after a GC pause, laptop sleep, or network partition).
  Calling an ownership check before committing narrows the race window and does not
  close it. Either stay fail-closed (automatic reclaim only for strictly proven-dead
  local owners as in `strif.mkdir_lock`, or `reclaim_dead=False` with operator
  recovery), or pair timed leases with **fencing tokens**—making every commit
  conditional on a monotonic generation via create-only generation files, database
  transactions, or object-store CAS.

## Comparison Matrix

| Criterion | Lock-Free Layout (Per-Key / Write-Once / Gen Files / Per-Writer Log) | `strif.mkdir_lock` (`reclaim_dead=True` / `False`) | Git Lockfiles (`O_CREAT \| O_EXCL` `<target>.lock`) | Naive `mkdir` Lock (Age Reclaim / In-Place `rmdir`) | Kernel Advisory Locks (`flock` / `fcntl` / `LockFileEx`) | Transactional DB or Object-Store CAS |
| --- | --- | --- | --- | --- | --- | --- |
| **Local POSIX (Linux, macOS)** | Atomic replace or no-replace | Atomic 1-syscall staged rename; sub-ms | Atomic single-file create and rename commit | Atomic acquire; ABA bug on reclaim | `flock` per-OFD; `fcntl`/`lockf` broken across threads; `/tmp` unlink race | Atomic |
| **Windows (NTFS)** | Retry replace on `EPERM`/`EACCES`/`EBUSY` | Atomic rename; 1s `PermissionError` retry; NTFS junction refusal | Atomic create and rename commit | Needs `PermissionError` retry; cleanup races | `LockFileEx` mandatory byte-range; sharing-violation hazards | Atomic |
| **NFSv3 / NFSv4 / SMB** | Atomic rename (readers retry `ESTALE`/`ENOENT`); avoid shared `O_APPEND` | Server-atomic; lost NFSv3 `RENAME` recovery; no `lockd` | Server-atomic; no `lockd` | Server-atomic acquire; ABA bug on reclaim | Dir fd silently host-local; `nolock` silent; NFSv3 NLM dead-client wedges and hangs; NFSv4 `EBADF` on `O_RDONLY` | Independent of FS |
| **Object-store FUSE (`gcsfuse`, `s3fs`)** | Single-writer ok; cross-mount flush gets `ESTALE` | Unsafe (`rmdir`/rename non-atomic, caches on, no dir `mtime`) | Unsafe (caches on, non-POSIX FUSE semantics) | Unsafe | Silently host-local (`no_flock=1`, `no_lock=1`) | Native (`ifGenerationMatch` / `If-None-Match`) |
| **Multi-thread (same process)** | Safe (distinct keys/writers) | Safe (`rename` excludes threads; per-path release serialization) | Safe (`O_EXCL` excludes threads) | Acquire safe; reclaim ABA fires across threads | `flock` needs separate `open()`; `fcntl`/`lockf` broken | Safe |
| **Sleep / `SIGSTOP` / pause safety** | N/A | Never evicts live holder (scoped dead-PID only, or `reclaim_dead=False`) | Never evicts live holder (operator clears) | Evicts live holder on age; displaced release deletes successor | Kernel-held locally; NFSv4 lease expiry can revoke | Timed leases require fencing |
| **ABA stale-reclaim safety** | N/A | Non-empty `.stale-<token>` tombstones and `.reclaiming-<24hex>` hazard guards | No automatic reclaim | Vulnerable (reproduced two-holder race) | Kernel-managed on crash (except NFSv3 client orphan) | Generation / version CAS |
| **Multi-file critical sections** | Needs generation coordination | Full mutual exclusion | Single target file per lockfile | Broken under stale reclaim | Only on verified fixed local regular file | Full ACID / CAS |

## Verification Boundary

Claims in this document fall into two explicit evidence categories:

- **Live-executed in CI and local test runs:** Linux (ext4, Python 3.11–3.15), macOS
  (APFS, Python 3.11 and 3.14, including `clang` ABI verification of
  `struct proc_bsdinfo` size and field offsets), and Windows (NTFS, Python 3.11 and
  3.14). The [`tests/test_mkdir_lock.py`](../tests/test_mkdir_lock.py) suite exercises
  AST stdlib-only enforcement, lazy-`ctypes` import isolation, multi-thread and
  multi-process non-atomic counter oracles, live host liveness, sidecar isolation,
  detach-first stage pruning, mixed-timeout and concurrent-pruner hazard-guard races,
  dual-missing Linux `pidns`, post-rename `KeyboardInterrupt` recovery, POSIX FIFO
  `timeout=0` nonblocking reads, `chdir` with relative paths, and Windows NTFS
  junction/reparse-point and `PermissionError` retry paths.
- **Verified from primary source code, RFCs, and unit mocks (not live-executed against
  live network mounts):** NFSv3, NFSv4, SMB, and `gcsfuse`. Protocol handling for lost
  NFSv3 `RENAME` replies, NFS single-close flush errors, and Windows/Linux platform
  branches is covered by deterministic fault-injection unit tests rather than live
  network-mount CI runners.

## Primary-Source References

- **Linux kernel (`torvalds/linux`) and protocol specifications:**
  - `fs/locks.c` (`SYSCALL_DEFINE2(flock)`, `flock_make_lock`, `check_fmode_for_setlk`,
    `locks_remove_posix`)
  - `fs/nfs/dir.c` (`nfs_dir_operations` lacking `.flock`/`.lock`)
  - `fs/nfs/file.c` (`nfs_file_operations`, `nfs_flock`, `NFS_MOUNT_LOCAL_FLOCK`,
    `nfs_file_write` / `IOCB_APPEND`)
  - `fs/nfs/nfs3proc.c`, `fs/nfs/nfs4proc.c` (commit
    [`55725513`](https://github.com/torvalds/linux/commit/55725513b5ef9d462aa3e18527658a0362aaae83)),
    `fs/nfs/nfs4state.c`
  - `fs/lockd/clntproc.c`, `fs/lockd/svclock.c`, `fs/lockd/svcsubs.c`, `fs/nfsd/lockd.c`
  - `fs/fuse/inode.c` (`no_lock`, `no_flock`), `fs/fuse/file.c`
  - [RFC 1813: NFS Version 3 Protocol Specification (§3.3.14 `RENAME`, §4.3 Duplicate Request Cache / `MKDIR`)](https://www.rfc-editor.org/rfc/rfc1813)
  - [RFC 7530: NFS Version 4 Protocol (§16.26 `RENAME`)](https://www.rfc-editor.org/rfc/rfc7530)
  - [`flock(2)`](https://man7.org/linux/man-pages/man2/flock.2.html) and
    [`nfs(5)`](https://man7.org/linux/man-pages/man5/nfs.5.html)
- **Git lockfile implementation (`git/git`):**
  - [`lockfile.h`](https://github.com/git/git/blob/master/lockfile.h) (`LOCK_SUFFIX`,
    `LOCK_PID_INFIX "~pid"`, `core.lockfilePid`)
  - [`lockfile.c`](https://github.com/git/git/blob/master/lockfile.c) (`lock_file`,
    `lock_file_timeout`, `unable_to_lock_message`, `commit_lock_file`,
    `rollback_lock_file`)
  - [`tempfile.c`](https://github.com/git/git/blob/master/tempfile.c)
    (`repo_create_tempfile_mode` with `O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC`, `atexit`
    and signal cleanup)
- **Language runtimes, FUSE, and storage specifications:**
  - [`python/cpython`](https://github.com/python/cpython): `Modules/posixmodule.c`
    (`os_kill_impl` on Windows mapping `0 == CTRL_C_EVENT`) and `Doc/library/os.rst`
  - [`libuv/libuv`](https://github.com/libuv/libuv): `src/win/process.c` (`uv_kill`,
    `uv__kill`)
  - [`GoogleCloudPlatform/gcsfuse`](https://github.com/GoogleCloudPlatform/gcsfuse):
    `docs/semantics.md`, `cmd/mount.go`, `internal/fs/fs.go`
  - [`jacobsa/fuse`](https://github.com/jacobsa/fuse): `connection.go`,
    `fuseutil/not_implemented_file_system.go`
  - [SQLite Uniform Resource Identifiers (`immutable=1`)](https://www.sqlite.org/uri.html)
  - [`Stebalien/tempfile`](https://github.com/Stebalien/tempfile):
    `NamedTempFile::persist` and `persist_noclobber` (`renameat2` / `renameatx_np` /
    hard-link fallback)

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
