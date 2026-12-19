# Cross-Platform File Locking and Filesystem Concurrency

This document is the design rationale and wire-format specification backing
[`strif.mkdir_lock`](../src/strif/mkdir_lock.py). It is organized into two parts:

- **Part 1: Rationale**—primary-source evidence on why `flock`-free filesystem locks
  are often preferable, how `strif.mkdir_lock` compares with Git’s lockfiles, how to
  choose the right concurrency tier, and a first-principles derivation of every piece of
  the protocol.
- **Part 2: `strif` Directory Lock Format and Protocol Specification (`mkdir_lock/v1.0`)**—
  the normative on-disk layout, ID grammar, JSON schemas, protocol rules, liveness rules,
  error boundaries, and major/minor compatibility rules.

---

# Part 1: Rationale (First Principles and Primary-Source Evidence)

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
  (`fs/nfsd/lockd.c`, `fs/nfsd/svcsubs.c`) checks server-side write permission and maps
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

| Aspect | Git Lockfiles (`lockfile.h` / `lockfile.c` / `tempfile.c`) | `strif.mkdir_lock` (`mkdir_lock/v1.0`) |
| --- | --- | --- |
| **Underlying primitive** | Regular file created via `open(..., O_RDWR \| O_CREAT \| O_EXCL \| O_CLOEXEC, mode)` (`repo_create_tempfile_mode`), retrying `EEXIST` with jittered quadratic backoff (`lock_file_timeout`). | Pre-populated staging directory `.<name>.locktmp/stage-<id>/lock_info.json`, published in one atomic `os.rename(stage_dir, lock_path)` syscall. |
| **What it protects** | Updating a **single target file**: Git writes new contents directly into `<target>.lock` and commits and unlocks atomically via `rename("<target>.lock", "<target>")` (`commit_lock_file`). Readers stay unblocked. | **Arbitrary multi-file critical sections** (or read-modify-write sequences paired with `atomic_write_text()` / `atomic_output_file()`), separate from target data paths. |
| **Owner metadata** | None by default. Optional `core.lockfilePid` writes a sibling `<target>~pid.lock` sidecar (`LOCK_PID_INFIX "~pid"`, valid on Windows and forbidden in Git refnames) strictly for diagnostic hints in `unable_to_lock_message()`. | Always born non-empty with self-identifying `lock_info.json` (`"format": "mkdir_lock/v1.0"`) inside `lock_path`, recording `(lock_name, token, acquired_at)` and nested `owner` identity `(pid, host, boot_id, pidns, create_time, start_ticks)`. |
| **Crash cleanup** | `atexit(3)` and signal handlers (`tempfile.c`, gated on `p->owner == getpid()` so forked children never delete parent locks). **Zero automatic stale-lock breaking** after `SIGKILL` or power loss—operators inspect and remove `<target>.lock`. | **Fail-closed scoped dead-owner recovery** by default (`reclaim_dead=True`): quarantines strictly proven-dead local holders via `stale-<token>` tombstones and `guard-<id>` hazard pointers inside ephemeral `.<name>.locktmp/`, while never evicting live, remote, or ambiguous owners. Pass `reclaim_dead=False` for Git-style operator-only mode. |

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
     state; catching broader exceptions or checking `Path.exists()` turns transient I/O
     or permission errors into silent overwrites with defaults.)*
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

## First-Principles Derivation: Why Each Piece Exists

Directory creation (`mkdir(2)`) and non-empty directory `rename(2)` are server-atomic
across Linux, macOS, Windows NTFS (`MoveFileExW` without replace), SMB, and NFSv3/NFSv4,
and exclude threads within one process without requiring a separate `threading.Lock`.
Portable protocols avoid `link(2)` because hard links are unsupported on FAT/exFAT, some
SMB shares, and `gcsfuse` (`ENOSYS`).

However, POSIX and Windows lack **three atomic syscalls** that a naive directory lock
secretly wishes existed:

1. **No atomic `create_dir_with_file(path, lock_info.json)`:** A classic `mkdir(lock_path)`
   followed by writing `lock_info.json` creates an empty-directory window. During that
   window, readers cannot tell whether `lock_path` is a fresh lock still initializing or
   a half-deleted directory, and POSIX `rename(non_empty_dir, existing_empty_dir)`
   silently overwrites an empty directory!
   - **Solution—`stage-<id>/lock_info.json` and 1-syscall `os.rename(stage, lock_path)`:**
     Every lock is born **non-empty** with complete, self-identifying `lock_info.json` in a
     single atomic syscall. Because POSIX `rename` onto a *non-empty* directory fails
     atomically with `ENOTEMPTY`/`EEXIST`, no second acquirer can ever overwrite a held
     lock.
2. **No atomic `rename_if_inode_equals(lock_path, dst, expected_ino)` and no atomic
   `rmdir_if_inode_equals(lock_path, expected_ino)`:** Between inspecting `lock_path`
   (seeing dead owner `T` or our own handle `T`) and calling `os.rename` or `os.rmdir`,
   an actor can pause (OS preemption, GC, NFS stall). While paused, another actor can
   release or reclaim `T` and a live successor `S` can acquire `lock_path`. When the
   paused actor resumes:
   - Calling `unlink(lock_path/lock_info.json)` + `rmdir(lock_path)` deletes `S`’s live lock.
   - Calling `os.rename(lock_path, unique_random_name)` moves `S`’s live lock out of the
     way and admits a second holder!
   - **Solution—deterministic non-empty `stale-<token>/` tombstone:** Every release
     (including self-release) and every dead-owner quarantine renames `lock_path` into
     the **token-deterministic** path `stale-<token>/`. The first actor to move token
     `T` occupies `stale-<T>/` with `T`’s non-empty directory (`lock_info.json` inside). Any
     delayed second actor targeting `T` executes `os.rename(lock_path, stale-<T>)` and
     collides atomically against the non-empty `stale-<T>/` (`ENOTEMPTY`/`EEXIST`),
     leaving successor `S` untouched.
3. **Tombstone lifetime versus cleanup (who can delete `stale-<T>/` safely?):**
   If a fast caller deletes `stale-<T>/` while a delayed actor is still poised to execute
   `os.rename(lock_path, stale-<T>)`, the deterministic collision barrier disappears.
   - **Solution—`guard-<id>` hazard pointers and `clean-<id>` detach-first cleanup:**
     - Every actor that can ever execute `os.rename(lock_path, stale-<T>)` (every
       releaser, every dead-owner reclaimer, and every stale-tombstone pruner) **first**
       publishes a `guard-<id>` regular file naming `target_token: T` *before* its final
       identity check.
     - By Dekker store-load ordering, after a releaser moves `lock_path -> stale-<T>`,
       if its guard scan sees **zero** other guards for `T` (and zero unreadable guards),
       no other actor can ever execute `os.rename(lock_path, stale-<T>)`—so the releaser
       immediately detaches `stale-<T>` to `clean-<id>` and removes it, leaving zero
       tombstones on uncontested acquire/release cycles. If another guard *is* present,
       `stale-<T>` stays intact for retention (`max(300s, timeout + 300s)`) and until no
       live/unknown guard protects `T`.
     - Detaching `stage-<id>` and `stale-<T>` to a private `clean-<id>` *before*
       unlinking `lock_info.json` ensures a paused acquirer can never publish a
       partially-pruned empty `stage-<id>` into `lock_path`, and a paused releaser can
       never see an empty `stale-<T>`.

### Why One Ephemeral `.<name>.locktmp/` Directory and Timestamped Base36 IDs?

Putting all four transient sidecars inside a single ephemeral sibling directory
`<parent>/.<name>.locktmp/` (removed via atomic `os.rmdir()` whenever empty) solves four
practical problems by construction:

- **Zero clutter & `O(1)` scanning:** When unlocked (uncontended), `<parent>` has **0**
  lock files or directories; while locked (uncontended), `<parent>` has only `<name>/`.
  Guard scans and sidecar pruning inspect only `.<name>.locktmp/` rather than scanning
  `<parent>` (which may hold tens of thousands of user data files), and `<parent>` never
  even sees transient clock-probe files.
- **Case-insensitive safety by construction:** On case-insensitive volumes (macOS APFS,
  Windows NTFS), `.RECORD.LOCK.locktmp` and `.record.lock.locktmp` resolve to the
  **exact same directory inode**, and entries inside carry no lock-name prefix
  (`stage-<id>`, `stale-<token>`, `clean-<id>`, `guard-<id>`). Mixed-case callers
  automatically see each other’s guards and tombstones.
- **Minimal filename overhead (`NAME_MAX - 9`):** `.<name>.locktmp` adds only **9
  bytes** to `<name>` (supporting up to **246-byte** basenames on `NAME_MAX = 255` and
  134 bytes on eCryptfs `143`), while entries inside `.<name>.locktmp/` have fixed
  bounded lengths (`<= 70` bytes). Any lock name accepted at acquisition is guaranteed
  to fit release, quarantine, and pruning.
- **Human-readable chronological IDs:** Using `strif`’s UTC-timestamped base36 ID format
  (`YYYYMMDDTHHMMSSZ-ffffff-<base36>`, 96-bit cryptographic entropy, lowercase `[0-9a-z]`)
  means `ls -la .*.locktmp/` sorts chronologically and shows exact UTC timestamps at a
  glance during crash triage, while remaining case-insensitive and filename-safe.

## Operational Boundaries and Non-Goals

- **Exclusive ownership of `lock_path`, `lock_info.json`, and `.<name>.locktmp/`:** POSIX
  `rename(non_empty_dir, existing_empty_dir)` silently overwrites an *empty* directory,
  whereas renaming onto a *non-empty* directory fails atomically (`ENOTEMPTY`/`EEXIST`).
  Never share `lock_path` with bare-`mkdir` callers, never create an empty directory at
  `lock_path`, never delete `lock_info.json`, and never store unrelated files inside
  `lock_path` or `.<name>.locktmp/`.
- **Not for object-store FUSE mounts (`gcsfuse`, `s3fs`, `rclone mount`):** Object-store
  FUSE layers do not implement POSIX directory locking semantics.
  On `gcsfuse` (verified against `GoogleCloudPlatform/gcsfuse` and `jacobsa/fuse`),
  `flock`/`fcntl` are silently host-local (`no_flock=1`, `no_lock=1`), hard links return
  `ENOSYS`, `rmdir` is non-atomic (list prefix then delete placeholder), stat/type
  caches default on (60s TTL, 5s negative cache), directory `mtime` is untracked,
  flat-bucket directory `rename` is disabled by default, hierarchical-namespace
  directory rename onto an empty target uses a non-atomic two-step `DeleteChildDir`
  followed by `RenameFolder`, and concurrent cross-mount object flushes fail with
  `ESTALE`. Use a real POSIX shared filesystem or database for active mutable
  coordination and explicit verified sync to object storage for archives.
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

| Criterion | Lock-Free Layout (Per-Key / Write-Once / Gen Files / Per-Writer Log) | `strif.mkdir_lock` (`mkdir_lock/v1.0`) | Git Lockfiles (`O_CREAT \| O_EXCL` `<target>.lock`) | Naive `mkdir` Lock (Age Reclaim / In-Place `rmdir`) | Kernel Advisory Locks (`flock` / `fcntl` / `LockFileEx`) | Transactional DB or Object-Store CAS |
| --- | --- | --- | --- | --- | --- | --- |
| **Local POSIX (Linux, macOS)** | Atomic replace or no-replace | Atomic 1-syscall staged rename; sub-ms | Atomic single-file create and rename commit | Atomic acquire; ABA bug on reclaim | `flock` per-OFD; `fcntl`/`lockf` broken across threads; `/tmp` unlink race | Atomic |
| **Windows (NTFS)** | Retry replace on `EPERM`/`EACCES`/`EBUSY` | Atomic rename; 1s `PermissionError` retry; NTFS junction refusal | Atomic create and rename commit | Needs `PermissionError` retry; cleanup races | `LockFileEx` mandatory byte-range; sharing-violation hazards | Atomic |
| **NFSv3 / NFSv4 / SMB** | Atomic rename (readers retry `ESTALE`/`ENOENT`); avoid shared `O_APPEND` | Server-atomic; lost NFSv3 `RENAME` recovery; no `lockd` | Server-atomic; no `lockd` | Server-atomic acquire; ABA bug on reclaim | Dir fd silently host-local; `nolock` silent; NFSv3 NLM dead-client wedges and hangs; NFSv4 `EBADF` on `O_RDONLY` | Independent of FS |
| **Object-store FUSE (`gcsfuse`, `s3fs`)** | Single-writer ok; cross-mount flush gets `ESTALE` | Unsafe (`rmdir`/rename non-atomic, caches on, no dir `mtime`) | Unsafe (caches on, non-POSIX FUSE semantics) | Unsafe | Silently host-local (`no_flock=1`, `no_lock=1`) | Native (`ifGenerationMatch` / `If-None-Match`) |
| **Multi-thread (same process)** | Safe (distinct keys/writers) | Safe (`rename` excludes threads; per-path release serialization) | Safe (`O_EXCL` excludes threads) | Acquire safe; reclaim ABA fires across threads | `flock` needs separate `open()`; `fcntl`/`lockf` broken | Safe |
| **Sleep / `SIGSTOP` / pause safety** | N/A | Never evicts live holder (scoped dead-PID only, or `reclaim_dead=False`) | Never evicts live holder (operator clears) | Evicts live holder on age; displaced release deletes successor | Kernel-held locally; NFSv4 lease expiry can revoke | Timed leases require fencing |
| **ABA stale-reclaim safety** | N/A | Non-empty `stale-<token>` tombstones and `guard-<id>` hazard pointers in `.<name>.locktmp/` | No automatic reclaim | Vulnerable (reproduced two-holder race) | Kernel-managed on crash (except NFSv3 client orphan) | Generation / version CAS |
| **Multi-file critical sections** | Needs generation coordination | Full mutual exclusion | Single target file per lockfile | Broken under stale reclaim | Only on verified fixed local regular file | Full ACID / CAS |

## Verification Boundary

Claims in this document fall into two explicit evidence categories:

- **Live-executed in CI and local test runs:** Linux (ext4, Python 3.11–3.15), macOS
  (APFS, Python 3.11 and 3.14, including `clang` ABI verification of
  `struct proc_bsdinfo` size and field offsets), and Windows (NTFS, Python 3.11 and
  3.14). The [`tests/test_mkdir_lock.py`](../tests/test_mkdir_lock.py) suite exercises
  single-file AST stdlib-only enforcement, lazy-`ctypes` import isolation, multi-thread
  and multi-process non-atomic counter oracles, live host liveness, ephemeral
  `.<name>.locktmp/` cleanup and symlink refusal, `mkdir_lock/v1.1` minor compatibility
  and `mkdir_lock/v2.0` fail-closed isolation, sidecar verification, detach-first stage
  pruning, delayed cross-process self-release protection, mixed-case and `ESTALE`
  guard-scan fault injection, `NAME_MAX - 9` component-limit boundary checks, ambiguous
  post-rename `EIO` and lost-reply `lock_info.json` `EIO`/`ESTALE` reconciliation,
  `ESTALE` mtime-refresh deadline bounds, strict release `EIO` propagation, `mkdir_lock()`
  normal-exit release `OSError` propagation and body-exception preservation, 5,000-digit
  format-string and NUL/surrogate `lock_name` fail-closed tests, nested `owner` schema
  validation, mixed-timeout and concurrent-pruner hazard-guard races, dual-missing Linux
  `pidns`, post-rename `KeyboardInterrupt` recovery, POSIX FIFO `timeout=0` nonblocking
  reads, `chdir` with relative paths, README read-modify-write `EIO`/`EACCES`
  preservation, and Windows NTFS junction/reparse-point and `PermissionError` retry paths.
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

---

# Part 2: `strif` Directory Lock Format and Protocol Specification (`mkdir_lock/v1.0`)

This specification defines the on-disk format and protocol invariants for
`mkdir_lock/v1.0` (`LOCK_FORMAT_VERSION = "mkdir_lock/v1.0"`).

## On-Disk Layout

For a lock at `<parent>/<name>`:

- **`<parent>/<name>/`**—the mutex directory itself. Exists **only** while locked, and
  contains exactly one regular file:
  - **`<parent>/<name>/lock_info.json`** (`LOCK_INFO_FILE_NAME`): JSON lock info record
    (`<= 64 KiB`).
- **`<parent>/.<name>.locktmp/`**—ephemeral administration directory on the same
  filesystem mount. Created on demand and removed via atomic `os.rmdir()` whenever
  empty. All transient sidecars live exclusively inside this directory:
  - **`stage-<id>/lock_info.json`**—staging directory containing `lock_info.json` before
    1-syscall `os.rename()` into `<parent>/<name>/`.
  - **`stale-<token>/lock_info.json`**—non-empty deterministic tombstone holding a
    released or quarantined lock directory.
  - **`clean-<id>/`** or **`clean-<id>`**—private detached directory for immediate
    release cleanup and detach-first pruning, or temporary regular file for atomic
    guard publication and filesystem clock probing.
  - **`guard-<id>`**—regular-file hazard pointer protecting `stale-<token>/` while a
    release, dead-owner quarantine, or pruner is active.

In steady state:

- **Unlocked (uncontended):** `<parent>` contains neither `<name>/` nor
  `.<name>.locktmp/`.
- **Locked (uncontended):** `<parent>` contains only `<name>/` (with `lock_info.json` inside).
- **Contended or post-crash:** `<parent>` contains at most `<name>/` and one
  `.<name>.locktmp/` directory.

### Recommended Naming, `.gitignore`, and Crash Triage

Name lock paths `*.lock` (for example `state/index.lock`). Their ephemeral
administration directories match the glob `.*.locktmp/`. Repositories should ignore
both:

```gitignore
# strif mkdir_lock lock directories and ephemeral admin directories
*.lock/
.*.locktmp/
```

For crash triage, `ls -la .*.locktmp/` lists any retained tombstones, guards, or
abandoned stage directories in chronological order because generated IDs begin with a
UTC ISO timestamp.

## Identifier Grammar

Generated tokens and sidecar IDs use `strif`’s timestamped base36 format:

```text
<YYYYMMDD>T<HHMMSS>Z-<ffffff>-<base36>
```

- Timestamp: fixed-width UTC `YYYYMMDDTHHMMSSZ` plus 6-digit microsecond `ffffff`.
- Random suffix: 96 bits of cryptographic randomness (`secrets.randbits(96)`) encoded in
  lowercase base36 `[0-9a-z]` (1–19 characters; regex
  `^[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-z]{1,24}$`).
- `lock_info.json` token parser accepts safe ASCII tokens matching `^[A-Za-z0-9_-]{1,64}$`;
  automated sidecar pruning strictly matches only generated timestamped base36 entries
  (`^(stage|stale|clean)-[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-z]{1,24}$`).

## JSON Schemas (`<= 64 KiB` UTF-8)

Both `lock_info.json` and `guard-<id>` embed the same nested `"owner"` process-identity
object, recording `(pid, host, boot_id, pidns, create_time, start_ticks)`.

### `lock_info.json` (inside `<name>/`, `stage-<id>/`, `stale-<token>/`, `clean-<id>/`)

```json
{
  "format": "mkdir_lock/v1.0",
  "lock_name": "index.lock",
  "token": "20261219T143012Z-481920-k8f2x9q1m0v7c3b5p4n",
  "acquired_at": "2026-12-19T14:30:12.481920Z",
  "owner": {
    "pid": 12345,
    "host": "worker-01.example",
    "boot_id": "550e8400-e29b-41d4-a716-446655440000",
    "pidns": "pid:[4026531836]",
    "create_time": 1766154600.125,
    "start_ticks": 987654
  }
}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `format` | `str` | Self-identifying wire format (`"mkdir_lock/v1.0"`). |
| `lock_name` | `str` | Exact basename of `lock_path` at acquisition time. |
| `token` | `str` | Unique per-acquisition token (generated timestamped base36 ID). |
| `acquired_at` | `str` | UTC ISO 8601 staging timestamp (`YYYY-MM-DDTHH:MM:SS.ffffffZ`). |
| `owner` | `object` | Nested process-identity object (required: integer `pid` and string `host`). |
| `owner.pid` | `int` | Owning process ID (`os.getpid()`). |
| `owner.host` | `str` | Local hostname (`platform.node()`). |
| `owner.boot_id` | `str \| null` | OS boot session ID (Linux `boot_id`, macOS `kern.bootsessionuuid` / `boot:<epoch>`, Windows `boot:<epoch>`). |
| `owner.pidns` | `str \| null` | Linux PID namespace link target (`pid:[...]`); `null` on non-Linux. |
| `owner.create_time` | `float \| null` | Process creation timestamp (Unix seconds). |
| `owner.start_ticks` | `int \| null` | Monotonic Linux `/proc/<pid>/stat` field 22 ticks (`null` on non-Linux). |

### `guard-<id>` (regular file inside `.<name>.locktmp/`)

```json
{
  "format": "mkdir_lock/v1.0",
  "kind": "reclaim_guard",
  "lock_name": "index.lock",
  "target_token": "20261219T143012Z-481920-k8f2x9q1m0v7c3b5p4n",
  "owner": {
    "pid": 12346,
    "host": "worker-01.example",
    "boot_id": "550e8400-e29b-41d4-a716-446655440000",
    "pidns": "pid:[4026531836]",
    "create_time": 1766154605.5,
    "start_ticks": 988100
  }
}
```

Staged via `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC` into
`.<name>.locktmp/clean-<id>` and published atomically via `os.rename()` to
`.<name>.locktmp/guard-<id>`.

## Normative Protocol Rules

### 1. Path Anchoring and `.<name>.locktmp/` Lifecycle

- Reject empty paths and raw trailing `.` or `..` components before normalization.
- Anchor relative paths against `os.getcwd()` at call time without resolving a final
  symlink so `os.chdir()` inside a critical section cannot strand release and planted
  symlinks at `lock_path` raise `NotADirectoryError`.
- `_ensure_locktmp_dir` creates `<parent>/.<name>.locktmp` as a real directory and
  immediately raises `NotADirectoryError` if the path is a symlink, Windows NTFS
  reparse point/junction, or non-directory.
- Creation inside `.<name>.locktmp/` retries `ENOENT`, `EINVAL` (macOS APFS
  unlinked-parent-vnode window), `ESTALE` (NFS), and Windows transient
  `PermissionError` (`STATUS_DELETE_PENDING`) up to a small bound (64 attempts with
  brief backoff) to tolerate concurrent `os.rmdir(locktmp)` when empty. Once any entry
  exists inside `locktmp`, `locktmp` is kernel-pinned against concurrent `rmdir`.
- Every exit path performs a best-effort `_try_remove_empty_locktmp` (verifying
  non-symlink/non-reparse directory before `os.rmdir`, ignoring `ENOTEMPTY`/`ENOENT`).

### 2. Acquire (`acquire_mkdir_lock`)

1. Ensure `<parent>` exists (`mkdir(parents=True, exist_ok=True)`).
2. Stage `.<name>.locktmp/stage-<token>/lock_info.json` (detaching `fd` before `os.close()`
   so NFS flush errors on `close()` are never masked by a second `os.close()`). Capture
   `(dev, ino)` via `lstat(stage_dir)`.
3. Attempt atomic publication via `os.rename(stage_dir, lock_path)` (retrying Windows
   transient `PermissionError` up to `deadline`):
   - **Success:** Mark `stage_consumed = True`, touch `lock_path` `mtime`, run
     `_prune_expired_sidecars(lock_path, max(300s, timeout + 300s))`, attempt
     `_try_remove_empty_locktmp`, and return `MkdirLock(lock_path, token, dev, ino)`. If
     any `BaseException` fires during post-commit steps, release the newly committed
     handle before re-raising.
   - **`FileNotFoundError` (lost NFSv3 `RENAME` reply or pruned stage):** If `stage_dir`
     still exists, re-raise. Otherwise inspect `lock_path` strictly
     (`raise_on_error=True`, propagating genuine I/O failures such as `EIO`/`ESTALE` from
     opening, stating, or reading `lock_info.json` while `rename_attempted` and
     `(token, dev, ino)` remain intact for outer `BaseException` reconciliation): if
     `token` and `(dev, ino)` match our stage, recover and complete commit; else clear
     `rename_attempted` and rebuild a fresh `stage-<new_id>` if time remains before
     `deadline`.
   - **Contention (`FileExistsError`, `ENOTEMPTY`, `EEXIST`):** Clear `rename_attempted`
     and inspect `lock_path`:
     - `not_a_dir`: raise `NotADirectoryError` immediately without spinning.
     - `unexpected`: fail closed (log debug, do not reclaim).
     - `valid` with `reclaim_dead=True` and scoped liveness strictly `False`: attempt
       dead-owner quarantine (below). If quarantine fails, rate-limit sidecar pruning to
       at most once per second and retry quarantine once only if pruning removed an
       entry. Bound post-deadline immediate retries to at most 1 so `timeout=0` never
       spins unboundedly.
   - **Ambiguous error or interrupt (`EIO`, `KeyboardInterrupt`, etc.):** Keep
     `rename_attempted = True`; the outer `except BaseException:` handler calls
     `release_mkdir_lock(lock_path, token=token, expected_dev=..., expected_ino=...)`
     so a post-commit failure cleans up only a proven match of our own `(token, dev,
     ino)` while a pre-commit failure leaves any existing holder undisturbed.
4. Refresh `stage_dir` `mtime` every `retention / 4` seconds during long waits so
   concurrent pruners never treat an active waiter’s stage directory as abandoned.

### 3. Unified Guarded Release (`release_mkdir_lock`)

Every release—whether invoked by the owning process or another process—runs one unified
protocol serialized per canonical path within the local process:

1. Inspect `lock_path` strictly (`raise_on_error=True`). Return `False` on confirmed
   absence or `(token, dev, ino)` mismatch; raise `NotADirectoryError` on non-dir/symlink;
   raise `OSError` on I/O failures (`EIO`, `EACCES`, `EROFS`, `ESTALE`) or corrupt
   same-inode `lock_info.json`.
2. Publish `.<name>.locktmp/guard-<id>` naming `target_token` (`raise_on_error=True`).
3. Inside `try: ... finally: unlink(guard); _try_remove_empty_locktmp`:
   - Re-inspect `lock_path` (`raise_on_error=True`) and re-verify `(token, dev, ino)`.
   - Refresh `lock_path`’s `mtime` (`raise_on_error=True`) on the verified inode before
     renaming so `stale-<target_token>` is never born expired.
   - Execute `os.rename(lock_path, locktmp / f"stale-{target_token}")` (retrying Windows
     transient `PermissionError` up to `_WIN_RETRY_S = 1.0` with full re-inspection on
     each retry):
     - On `FileNotFoundError`: return `False`.
     - On `FileExistsError` / `ENOTEMPTY` / `EEXIST`: re-inspect `lock_path`
       (`raise_on_error=True`); if `(token, dev, ino)` no longer matches, return `False`
       (a concurrent releaser or reclaimer already moved this generation); otherwise
       re-raise.
   - Touch `stale-<target_token>` `mtime`.
   - While still holding `guard-<id>`, scan `.<name>.locktmp/` for any other `guard-*`
     (`exclude_names={guard.name}`, `prune_dead=False`):
     - If `not block_all and target_token not in blocked_tokens`: atomically rename
       `stale-<target_token>` to `clean-<new_id>` and remove `clean-<new_id>` (leaving
       zero tombstones on uncontested release).
     - Otherwise: leave `stale-<target_token>` intact so the delayed concurrent actor
       collides atomically and cannot displace a successor.
   - Return `True`.

**Context manager teardown (`mkdir_lock()`):** On a normal (non-raising) exit from a
`with mkdir_lock(...)` block, any `OSError` raised by `lease.release()` (such as `ENOSPC`
or a read-only `.<name>.locktmp/`) propagates to the caller so a live stranded lock is
never hidden. When the block body itself raised an exception, any secondary `OSError`
from `lease.release()` is logged as a warning and suppressed so the original body
exception is preserved. Callers that need to retry a failed release without risking
releasing a successor should use the split `acquire_mkdir_lock()` / `lock.release()` API,
whose `MkdirLock` handle stays bound to `(token, dev, ino)`.

### 4. Dead-Owner Quarantine (`reclaim_dead=True`)

1. Publish `.<name>.locktmp/guard-<id>` naming the dead `target_token`.
2. Inside `try: ... finally: unlink(guard); _try_remove_empty_locktmp`:
   - Re-inspect `lock_path` (`raise_on_error=True`) and verify `(token, dev, ino)` match.
   - Refresh `lock_path`’s `mtime` (`raise_on_error=True`) *before* renaming. Treat
     `ESTALE` as a failure (never `"absent"`).
   - Execute `os.rename(lock_path, locktmp / f"stale-{token}")` (retrying Windows
     transient `PermissionError` up to `deadline` with full re-inspection).
   - On success, touch `stale-<token>` `mtime` and return `True`; on `FileExistsError`
     or non-retryable `OSError`, return `False`.

### 5. Sidecar Verification and Hazard-Protected Pruning

1. List `.<name>.locktmp/` without following symlinks or NTFS reparse points
   (`O_DIRECTORY | O_NOFOLLOW` on POSIX, `lstat` on Windows). Never scan `<parent>`.
2. Match only generated timestamped base36 names (`stage-<id>`, `stale-<id>`,
   `clean-<id>`) and check `age > max(300s, timeout + 300s)` against filesystem time.
3. Before mutating any sidecar directory (and again after detaching to `clean-<id>`):
   - Require the directory to contain **only** `lock_info.json` (or be empty for
     `stage-*`/`clean-*`; empty `stale-*` is skipped).
   - Require valid JSON `<= 64 KiB` with compatible `"format"` (`mkdir_lock/v1.<minor>`),
     valid nested `"owner"` (`pid: int`, `host: str`), matching `lock_name` (exact match,
     or `lstat`-verified non-symlink `(dev, ino)` alias of `.<name>.locktmp` on
     case-insensitive/Unicode-normalizing volumes, rejecting embedded NULs, unrepresentable
     names, path separators, and `.`/`..`), and `token == suffix` (for
     `stage-*`/`stale-*`).
   - Skip symlinks, NTFS reparse points, multi-file directories, unrelated records,
     records missing `lock_name` or `"owner"`, and incompatible major versions untouched.
4. Detach expired `stage-*` and `stale-*` to a unique `clean-<new_id>` via `os.rename()`
   **before** unlinking `lock_info.json`.
5. Before pruning any expired `stale-<T>`:
   - Scan `.<name>.locktmp/` for all `guard-*` entries (`prune_dead=True`).
   - Skip if `block_all` is `True` or `T in blocked_tokens`.
   - Publish a temporary `guard-<id>` for `T`, re-scan `.<name>.locktmp/` excluding our
     own guard, verify `not block_all and T not in blocked_tokens`, detach and remove
     `stale-<T>`, then unlink our guard and attempt `_try_remove_empty_locktmp`.

### 6. Pure-Stdlib 3-OS Scoped Process Liveness

Internal liveness helpers in `strif.mkdir_lock` return `True` (alive), `False` (strictly
proven dead/recycled), or `None` (unknown — fail closed) using only the Python standard
library with **lazy `ctypes` loading** (so `import strif` and core acquire/release work
even on minimal Python builds without `_ctypes`):

- **Scope gate:** Require compatible `"format"` (`mkdir_lock/v1.<minor>`), exact
  `host == platform.node()`, non-null matching `boot_id` (±5s tolerance on `boot:<int>`
  fallbacks), and matching `pidns`. On Linux, both recorded and local `pidns` must be
  known and equal (`None == None` fails closed immediately without probing any PID).
- **Linux:** Reads `/proc/sys/kernel/random/boot_id`, `/proc/self/ns/pid`, and
  `/proc/<pid>/stat` for zombie/dead state (`Z`, `X`, `x`) and monotonic kernel
  `start_ticks` (immune to NTP `btime` steps). `ENOENT` on `/proc/<pid>/stat` falls
  through to `os.kill(pid, 0)` so `/proc` `hidepid=2` / `ProtectProc=invisible` never
  misclassifies another user’s live process (`EPERM` → alive; only `ESRCH` → dead).
- **macOS:** Uses an isolated `ctypes.CDLL(None, use_errno=True)` handle for
  `sysctlbyname("kern.bootsessionuuid")` (falling back to `kern.boottime`) and
  `proc_pidinfo(pid, PROC_PIDTBSDINFO=3, ...)` into the 136-byte `struct proc_bsdinfo`
  (`pbi_status` at byte 4, `SZOMB = 5`; `pbi_start_tvsec`/`pbi_start_tvusec` at bytes
  120–135).
- **Windows:** Uses an isolated typed 64-bit `ctypes.WinDLL("kernel32",
  use_last_error=True)` handle for `GetTickCount64()`, `OpenProcess(
  PROCESS_QUERY_LIMITED_INFORMATION)` → `GetExitCodeProcess` (`STILL_ACTIVE = 259`) →
  `GetProcessTimes` → `CloseHandle`. Python’s `os.kill(pid, 0)` is **never** called on
  Windows because CPython maps `0 == CTRL_C_EVENT` to `GenerateConsoleCtrlEvent`.

### 7. Error and Adversarial Boundary Semantics

- **Component length boundary:** `.<name>.locktmp` adds 9 bytes; names exceeding
  `NAME_MAX - 9` fail immediately with `ENAMETOOLONG` at acquisition before any lock is
  published.
- **Symlinks, NTFS junctions, and FIFOs:** POSIX opens `lock_path`, `.<name>.locktmp/`,
  `lock_info.json`, and `guard-*` with `O_NOFOLLOW | O_CLOEXEC` (and `O_NONBLOCK` for files,
  verifying `S_ISREG` before reading so planted FIFOs never hang even `timeout=0`).
  Windows checks `S_ISLNK`, `st_reparse_tag`, and `FILE_ATTRIBUTE_REPARSE_POINT`.
- **`ESTALE` fail-closed:** On `guard-*` open/`fstat`/`read` (or listing `locktmp`),
  only `FileNotFoundError` (`ENOENT`) denotes absence; `ESTALE` and every other
  `OSError` return `"unreadable"` (`block_all = True`), preserving tombstones. In
  `_refresh_verified_dead_dir_mtime`, `ESTALE` returns `"failed"` (or raises under
  `raise_on_error=True`), never `"absent"`.
- **Malformed metadata fail-closed:** Embedded NUL bytes, path separators, `.`/`..`, and
  unrepresentable names in `lock_name`, missing or invalid `"owner"` sub-objects, and
  oversized format-version digit strings are rejected as invalid metadata without raising
  `ValueError` or `UnicodeEncodeError`, leaving unrecognized records intact on disk.
- **Exception hierarchy:** `LockTimeoutError` inherits from `RuntimeError`, not
  `OSError`, so filesystem `except OSError:` handlers never accidentally swallow a
  timeout.

## Format Versioning and Compatibility

Every `lock_info.json` and `guard-<id>` record carries a self-identifying `"format"` field
matching:

```text
^mkdir_lock/v([1-9][0-9]{0,8})\.([0-9]{1,9})$
```

The current wire format is `"mkdir_lock/v1.0"` (`major = 1, minor = 0`).

- **Minor upgrades (`major == 1`, any `minor >= 0`, e.g. `mkdir_lock/v1.1`):**
  Strictly additive. Optional extra JSON fields are ignored; all required fields and
  the staged-rename / `stale-<token>` / `guard-<id>` / `.<name>.locktmp/` protocol
  invariants remain unchanged. Minor versions interoperate safely across rolling
  deployments.
- **Major upgrades (`major != 1`, e.g. `mkdir_lock/v2.0`) or missing/unrecognized
  `"format"`:** Fail closed everywhere:
  - **Inspection (`_inspect_lock_path`):** Returns `kind="unexpected"` with a clear
    diagnostic naming the observed format (for example,
    `unsupported lock format 'mkdir_lock/v2.0'`), preserving mutual exclusion, refusing
    automatic reclaim even for dead PIDs, and surfacing the mismatch directly in
    `LockTimeoutError`.
  - **Sidecar pruning (`_prune_expired_sidecars`):** Leaves incompatible or
    unrecognized `stage-*`, `stale-*`, and `clean-*` sidecars completely untouched.
  - **Guard scanning (`_scan_reclaim_guards`):** Treats any `guard-*` with an
    incompatible or unrecognized `"format"` as an active blocker (`block_all = True`)
    and never unlinks it.

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
