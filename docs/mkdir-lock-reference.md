# Cross-Platform File Locking and Filesystem Concurrency

This document is the design rationale and wire-format specification backing
[`strif.mkdir_locking`](../src/strif/mkdir_locking.py). It is organized into two parts:

- **Part 1: Rationale**—primary-source evidence on why `flock`-free filesystem locks
  are often preferable, how `strif.mkdir_lock` compares with Git’s lockfiles, how to
  choose the right concurrency tier, and a first-principles derivation of every piece of
  the protocol, followed by its semantics and limits, operator recovery, and adoption
  guidance.
- **Part 2: `strif` Directory Lock Format and Protocol Specification (`mkdir_lock/v1.0`)**—
  the normative on-disk layout, ID grammar, JSON schemas, protocol rules, liveness rules,
  error boundaries, and major/minor compatibility rules.

This document's URL
(`https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md`) is stable from
`v4.0.0` on: the library's docstrings and error messages link to it.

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
  `nlmclnt_proc` (`fs/lockd/clntproc.c`). On the server, `nlm_lookup_file`
  (`fs/lockd/svcsubs.c`) opens the file through Linux `nfsd`’s `nlm_fopen`
  (`fs/nfsd/lockd.c`), which checks server-side write permission and maps open errors to
  `-ENOLCK` or `-ESTALE`. Mounting with `nolock` or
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
  POSIX.1-2024) fixes process-scoping on Linux, macOS (XNU), and illumos, but is
  unavailable on Windows and the BSDs (FreeBSD, NetBSD, OpenBSD, DragonFly BSD) and
  retains kernel locks’ network-mount and unlink-race hazards.
- **Local-disk and Windows traps:** Even on confirmed local disks, kernel locks fail
  when callers place lock files under `$TMPDIR` (which differs across macOS
  `/var/folders` users, systemd `PrivateTmp` units, and containers), or when a cleaner
  such as `/tmp` or `/var/tmp` `tmpwatch` unlinks a lock file—admitting two concurrent
  `flock` holders on separate inodes. Re-verifying `fstat(fd) == lstat(path)` after
  locking protects only a waiter that opened the file before it was unlinked: if the file
  is unlinked during a hold, the holder keeps its lock on the old inode while the next
  caller creates, locks, and verifies a new one.
  On Windows and SMB, mandatory byte-range locking (`LockFileEx` / `msvcrt.locking`)
  carries different file-sharing and rename rules where open handles lacking
  `FILE_SHARE_DELETE` (including Python’s default `open()`) cause sharing-violation
  failures (`EPERM`, `EACCES`, `EBUSY`) or stalls across concurrent readers and writers.

Because “local” scripts routinely end up running against NFS home directories or SMB
shares, defaulting to a tested, zero-dependency `mkdir`-based lock avoids the
local-to-shared failure trap altogether.
On a local disk, a full uncontended `strif.mkdir_lock` acquire and release takes about a
millisecond at the median (1.1 to 1.5 ms on Linux ext4 over 2,000 cycles, depending on
the run; about 0.65 ms on tmpfs), with automatic scoped dead-PID recovery.
On NFS and SMB, it uses the same atomic namespace operations without invoking kernel
`lockd`; see Semantics and Limits for the cost on a network mount and the Verification
Boundary for what has been run live.

## Comparison with Git’s Lockfile Mechanism

Git’s lockfile protocol (verified against `git/git` `lockfile.h`, `lockfile.c`, and
`tempfile.c`) shares the same core philosophy as `strif.mkdir_lock`:

- **Both deliberately reject `flock`/`fcntl`/`LockFileEx`.** Both use visible,
  crash-inspectable filesystem paths, designed to behave the same on local POSIX disks,
  Windows, NFSv3/v4, and SMB without kernel NLM/lockd wedged state.
- **Neither breaks locks on elapsed age alone.** Both refuse to evict a live holder
  paused by laptop sleep, `SIGSTOP`, garbage collection, or an NFS stall.

The technical difference lies in **scope and crash recovery**:

| Aspect | Git Lockfiles (`lockfile.h` / `lockfile.c` / `tempfile.c`) | `strif.mkdir_lock` (`mkdir_lock/v1.0`) |
| --- | --- | --- |
| **Underlying primitive** | Regular file created via `open(..., O_RDWR \| O_CREAT \| O_EXCL \| O_CLOEXEC, mode)` (`repo_create_tempfile_mode`), retrying `EEXIST` with jittered quadratic backoff (`lock_file_timeout`). | Pre-populated staging directory `.<name>.locktmp/stage-<id>/lock_info.json`, published in one atomic `os.rename(stage_dir, lock_path)` syscall. |
| **What it protects** | Updating a **single target file**: Git writes new contents directly into `<target>.lock` and commits and unlocks atomically via `rename("<target>.lock", "<target>")` (`commit_lock_file`). Readers stay unblocked. | **Arbitrary multi-file critical sections** (or read-modify-write sequences paired with `atomic_write_text()` / `atomic_output_file()`), separate from target data paths. |
| **Owner metadata** | None by default. Optional `core.lockfilePid` writes a sibling `<target>~pid.lock` sidecar (`LOCK_PID_INFIX "~pid"`, valid on Windows and forbidden in Git refnames) strictly for diagnostic hints in `unable_to_lock_message()`. | Always born non-empty with self-identifying `lock_info.json` (`"format": "mkdir_lock/v1.0"`) inside `lock_path`, recording `(lock_name, token)` and nested `owner` identity `(pid, host, machine_id, boot_id, pidns, timens, instance_id, create_time, start_ticks)`. |
| **Crash cleanup** | `atexit(3)` and signal handlers (`tempfile.c`, gated on `p->owner == getpid()` so forked children never delete parent locks). **Zero automatic stale-lock breaking** after `SIGKILL` or power loss—operators inspect and remove `<target>.lock`. | **Fail-closed scoped dead-owner recovery** by default (`reclaim_dead=True`): quarantines strictly proven-dead holders on this machine via `stale-<token>` tombstones and `guard-<id>` hazard pointers inside ephemeral `.<name>.locktmp/`, while never evicting live, remote, or ambiguous owners (given unique machine IDs, and instance IDs that keep their contract; see Semantics and Limits). Like Git, the lock belongs to the acquiring process, so forked children never release it. Pass `reclaim_dead=False` for Git-style operator-only mode; operators release with the holder's token (see Operator Recovery). |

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
     4. Nothing (no `/tmp` cleaner, `tmpfiles.d` rule, or other process) can unlink or
        replace the lock file while any process might hold it, and every acquisition
        re-verifies `fstat(fd) == lstat(path)` after acquiring the lock.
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
       `stale-<T>` stays intact for retention (`timeout + 300s`) and until no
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
  Never share `lock_path` with bare-`mkdir` callers or any other lock protocol, never
  create an empty directory at `lock_path`, never delete `lock_info.json`, and never
  store unrelated files inside `lock_path` or `.<name>.locktmp/`.
- **Same-user participants:** `.<name>.locktmp/`, its entries, and the lock directory are
  created with the creating process's umask, and `.<name>.locktmp/` is created and
  removed by whichever process arrives first. Every process sharing a lock must therefore
  run as the same user, or share a group with umask `002` on a setgid, non-sticky parent
  directory. Sticky directories (`/tmp`, `/run/lock`, `/dev/shm`) are unsuitable for
  cross-user locks, because the sticky bit rejects a rename onto another user's lock.
  Outside this precondition the protocol still fails closed (no second holder, and
  nothing outside the lock's two directories is touched). A contender that finds another
  user's lock raises `PermissionError` at once when it may not replace that lock or when
  that user could not write into its `.<name>.locktmp/` (root, which can, is waited
  for), so a contender never waits in the holder's way. One case remains: a contender of
  another user killed between creating its own `.<name>.locktmp/` and removing it leaves
  a directory the holder cannot write into, and the holder's release raises
  `PermissionError` until that user or an operator removes the directory.
- **Records are readable by co-tenants:** `lock_info.json` and `guard-*` are created
  with mode `0644` (less the umask), so anyone who can read the parent directory can
  read the holder's host name, PID, boot ID, PID and time namespaces, and instance ID
  (stored as given, so never put a secret in it), and a keyed hash of its machine ID
  (never the machine ID itself). Cooperating processes must read these records, so
  restrict who can traverse the parent directory (for example mode `0700` for a single
  user, or `2770` for a group) where that disclosure is unacceptable.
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

## Semantics and Limits

- **Recovery is local-scope.** Without an instance ID shared by the holder and the
  contender (see Instance IDs), `reclaim_dead=True` reclaims only a holder proven dead on
  this machine (the same host name and machine ID) and in the same PID namespace, either
  in this boot or in an earlier boot; on Linux an earlier boot is proven only in the
  initial PID namespace (see the liveness rules in Part 2). After a container restart (a
  new PID namespace), a reboot of the host under a container or WSL2 distribution, a
  reboot of a machine whose machine ID cannot be read, or a crash on another host
  sharing the mount, the lock stays held until an operator releases it. That is the same
  end state as an NLM dead-client wedge, but the lock is a visible directory naming its
  holder, and one token-bound call releases it (see Operator Recovery).
- **Machine IDs must be unique.** The liveness scope assumes that a host name and a
  machine ID (a keyed hash of `/etc/machine-id`, the macOS hardware UUID, or the Windows
  `MachineGuid`) together identify one machine among those sharing the directory. On
  Linux (in the initial PID namespace) and on macOS, a record with this machine's name
  and machine ID but another exact boot ID is taken as proof that its owner exited. On
  Windows, any record with this machine's name and machine ID has its PID probed here,
  so the rule also relies on every process that records this `MachineGuid` being
  visible to `OpenProcess` on this machine. Same-named machines cloned from an image
  with a baked machine ID (an `/etc/machine-id` copied into the image, a Windows image
  cloned without `sysprep`) could therefore take each other's live locks; regenerate the
  machine ID on first boot (for example with `systemd-machine-id-setup`), or pass
  `reclaim_dead=False`. A process that runs in the initial PID namespace but reads an
  image's machine ID (a container started with the host's PID namespace, as with
  `--pid=host`) is such a clone too. Snapshot-cloned VMs (microVM snapshots, instant
  clones, CRIU restores) can share a boot ID as well. `localhost` and its variants, and
  `(none)` (the Linux kernel's node name until something sets one), never qualify for
  the earlier-boot rule.
- **Containers never reclaim across a reboot, unless an instance ID is set.** A
  container reads its image's machine ID, not its host's, and an image that installed
  `systemd` or `dbus` ships one, so every container from that image has the same machine
  ID on every host; its host name is often fixed too (`--hostname`, a StatefulSet pod
  name). On Linux the earlier-boot rule therefore applies only in the initial PID
  namespace: every boot's initial namespace has the same fixed number, while any other
  namespace is numbered when it is created, from numbers the kernel recycles, so an
  equal number on another boot or host proves nothing. A container, an LXC or
  `systemd-nspawn` system container, or a WSL2 distribution never reclaims a lock across
  a reboot of its host: an operator releases it (see Operator Recovery). For WSL2 the
  host is the WSL utility VM, not Windows: the VM shuts down once it has been idle for a
  minute (`vmIdleTimeout` in `.wslconfig`) and on `wsl --shutdown`, and an idle
  distribution is stopped after 15 seconds (`instanceIdleTimeout`) and starts again in a
  new PID namespace, which is a container restart. On WSL2 a lock stranded by a crash is
  therefore reclaimed only while the distribution keeps running. Within one boot and one
  PID namespace (until the container restarts), a container's dead holders are reclaimed
  as usual, because the boot ID differs on every other host. Processes that share a PID
  namespace but read different machine IDs (containers in a pod with
  `shareProcessNamespace`, a `--pid=host` tool and its host) are outside each other's
  scope, so neither reclaims the other's dead locks, which fails closed. Windows records
  have no PID-namespace field, so none of this covers Windows containers, which have not
  been tested: containers that share one `MachineGuid` must be able to see each other's
  processes, or pass `reclaim_dead=False`. A container, pod, or WSL2 distribution whose
  deployment keeps the instance-ID contract recovers its own dead holders across
  restarts and reboots (see Instance IDs).
- **`reclaim_dead=False` acts on no liveness inference.** It reclaims no lock and
  deletes no guard, with or without an instance ID, and every guard blocks the tombstone
  it protects. Leftovers of crashed processes then stay until a `reclaim_dead=True`
  caller or an operator removes them.
- **Owned by the acquiring process.** The owner record names one PID. A forked child
  neither holds nor releases its parent's lock: leaving a `with mkdir_lock()` block in
  the child does nothing, `MkdirLock.release()` in the child raises `RuntimeError`, and
  in-process release serialization is reset in the child (`os.register_at_fork`). If the
  acquirer exits while a child is still in the critical section, the lock becomes
  reclaimable. A deliberate cross-process release goes through
  `release_mkdir_lock(lock_path, token=...)`.
- **Not reentrant.** A nested acquire of the same path, even from the same thread, waits
  like any other contender and times out saying that this process holds the lock.
- **Lost locks are reported.** `MkdirLock.release()` returns `False` only when the lock at
  `lock_path` is no longer this acquisition (released by an operator, reclaimed, or
  removed by hand). A release rename whose reply was lost (NFSv3 or NFSv4.0) is
  recognized by the tombstone it created and still counts as this release.
  `mkdir_lock()` turns `False` into `LockLostError` on a normal exit from the block and a
  warning when the block raised. Calling the handle's `release()` inside the block ends
  the critical section there, and the block then skips its own release. When the release cannot tell (for example
  `.<name>.locktmp/` vanished under it while the lock is still ours), it raises `OSError`
  and the lock stays held, so the release can be retried. Both exceptions pickle with
  their attributes, so they cross `multiprocessing` and `concurrent.futures` boundaries.
- **Timeouts.** `timeout=0` makes a single attempt. There is no infinite wait: `timeout`
  must be finite and non-negative. Waiters sleep `poll_interval` scaled by a uniform
  random factor in `[0.5, 1.5]` between attempts, so they do not poll in phase. A
  timeout never expires a lock (see Choosing Timeouts).
- **Parent directories.** The parent of `lock_path` must exist unless the caller passes
  `make_parents=True`, so a mistyped path or an unmounted share fails instead of
  silently yielding a private lock.
- **Durability.** The staged record, and on POSIX its directory, is flushed before the
  commit rename (rule 2.2). On filesystems and drives that honor the flush, `lock_path`
  therefore holds either nothing or a complete record after an unclean shutdown, and
  rule 6 reclaims that record once it proves the owner dead: by the earlier-boot rule on
  macOS and in Linux's initial PID namespace, by the PID probe on Windows, by the
  instance-ID rule where one is set, and never with `reclaim_dead=False` (see Recovery
  is local-scope). Two cases fall outside that guarantee. A filesystem that reports that
  it cannot flush (rule 2.2) gets no flush and no warning. On macOS, `fsync()` hands the
  data to the drive without flushing the drive's write cache, so after a power loss the
  commit rename can survive while the record does not. Only `fcntl(F_FULLFSYNC)` orders
  them, at a cost that can reach tens of milliseconds per acquisition, which this
  library does not pay (SQLite also leaves its `fullfsync` pragma off by default); a
  record emptied that way is unexpected content (Operator Recovery, step 2). Sidecars
  whose data was lost (zero-length records and guards) are pruned after the retention
  period. Releases are not flushed: a release lost in a crash leaves the lock to the
  same recovery.
- **Cost.** On Linux ext4, `strace -c` over 300 uncontended cycles, less 100 cycles,
  counts 136 system calls per acquire-and-release cycle with CPython 3.14: most act on
  the lock's two directories, and the rest read `/proc` to build the owner records and
  flush the staged record. The flush added about 0.3 ms per cycle (median 0.91 to about
  1.2 ms) on a test VM whose ext4 disk is mounted `nobarrier`; on a disk that honors
  cache flushes, expect a journal commit and a flush, typically one to several
  milliseconds. On tmpfs the cycle stays about 0.5 ms. On a network mount,
  the namespace operations among them (`open`, `lstat`, `mkdir`, `rename`, `rmdir`,
  `unlink`, `utimensat`) are server round trips. Each poll by a waiter is a failed
  `rename` plus an inspection of the holder's record and, when the holder is local,
  `/proc` reads (or the platform equivalent) to probe it. Prefer coarse critical
  sections over many short ones on network mounts.

## Instance IDs

By default a lock is recovered only on the machine and in the PID namespace that took it
(see Semantics and Limits). A deployment can lift that limit with an instance ID: any
text of 1 to 255 code points (the text rule) that is not blank (empty after removing
leading and trailing Unicode whitespace) and holds no unexpanded `$(NAME)` or `${NAME}`
reference (`NAME` a letter or `_`, then letters, digits, or `_`). It is passed as
`instance_id=` to `mkdir_lock()`, `acquire_mkdir_lock()`, or `release_mkdir_lock()`
(where it is only recorded in the release's guard: a release judges no holder's
liveness), or else read from the `STRIF_LOCK_INSTANCE_ID` environment variable (empty
means none); any other value raises `ValueError` before anything is written. It is
recorded as given in `owner.instance_id`, and rule 6 treats a holder recorded under the
reader's own ID in another boot or PID namespace as dead. Windows records have no exact
boot ID or PID namespace, so there the ID only stands in for the machine ID in the PID
probe's scope.

> [!IMPORTANT]
> **Instance ID contract.** Setting an instance ID asserts:
>
> 1. Any holder recorded under this ID outside my own boot and PID namespace has exited.
> 2. Something other than this lock guarantees it: at most one live run uses the ID at any
>    moment, and every process of that run shares one boot and one PID namespace.
> 3. If that guarantee fails, a contender can take a live lock.

- **What it may name.** Any string, including a logical role. What makes it safe is not
  what it names but who guarantees one live run. If this lock is what enforces "one run",
  the ID is circular and unsafe.
- **Safe sources**, whose uniqueness the runtime enforces: a StatefulSet pod name
  (Kubernetes runs at most one pod per name unless one is force-deleted), a UUID created
  on a container's first start and kept in its own storage, or a unique host name for
  processes in the host's initial PID namespace. Containers of one pod that do not share a
  PID namespace (the default) need one ID each, such as `<pod>/<container>`.
- **Unsafe sources:** a Deployment's shared name, anything baked into an image or copied
  to every replica, an ID that old and new pods share during a rolling update, and an
  unexpanded reference, such as a Kubernetes `$(POD_NAME)` whose variable is defined
  later in the `env` list or not at all: Kubernetes leaves it literal, so every replica
  shares it. Define the variable first, or set the ID from `valueFrom.fieldRef` directly.
  This library rejects such a reference, and a blank value, rather than record it.
- **A daily pipeline.** `nightly-pipeline-2026-12-20` is unsafe if a scheduler retry, a
  cron on two machines, or a manual rerun can start a second run while the first is still
  working: the second run takes the live lock. It is safe only when something outside this
  lock forbids overlap, for example a Kubernetes CronJob with `concurrencyPolicy: Forbid`
  whose Job sets `podReplacementPolicy: Failed` (a retry waits until the failed pod has
  stopped), and no manual runs. The date is fine: runs for different dates have different
  IDs, so each applies the default rules to the other's locks.
- **The variable is inherited.** Child processes inherit `STRIF_LOCK_INSTANCE_ID`. A
  child launched into another PID namespace (a sandbox, a nested container, `unshare`)
  that keeps it breaks the contract: it judges its own parent's live lock to be from an
  earlier run and takes it. Unset the variable, or give such a child its own ID, before
  launching it.
- **Stable, or it recovers nothing.** The next run of the same place must use the same ID.
  A new random ID per start is safe but never recovers a lock.
- **Not a lease.** Taking over a stuck or crashed worker after a time limit needs a lease
  renewed on a timer, with fencing (see Timed leases are not mutexes). This lock has none,
  by design.
- **Recommendation.** Deployments that keep lock directories across restarts (on a volume
  or a shared mount) should set an instance ID from a safe source (above). Libraries and
  applications should pass one through or expose a setting, never invent one: only the
  deployment knows what guarantees one live run.

## Choosing Timeouts

- **A timeout never expires a lock.** `timeout` bounds how long one caller waits, and
  this library has no age-based expiry, by design (see Timed leases are not mutexes). A
  holder that is dead but cannot be proven dead keeps the lock until an operator releases
  it or a contender with its instance ID reclaims it. Until then every waiter fails with
  `LockTimeoutError` after its own timeout; a longer timeout only delays that error.
- **Size `timeout` to the longest legitimate critical section times the number of
  processes that may wait for the lock at once, plus a margin**, not to how long you would
  wait for a dead holder. There is no queue and no fairness: waiters poll independently,
  so one waiter can lose several rounds in a row, and nothing bounds an unlucky one.
  - `timeout=0`: a try-lock.
  - A few seconds: interactive command-line tools, which should fail fast with a clear
    message.
  - The default 30 seconds: short critical sections, such as index or metadata updates.
  - Minutes: batch steps that hold the lock across long work.
- **`poll_interval`.** The default 50 ms suits local disks. On NFS or SMB, 0.25 to 1
  second cuts metadata traffic (each poll costs server round trips; see Cost).
- **On `LockTimeoutError`**, show its message (it names the holder's host, PID, and
  token, and in every case but a running holder the release call), and branch on its
  `holder_state` rather than retrying silently in a loop:
  - `"running"` (the holder is running on this machine, possibly this very process, since
    the lock is not reentrant) or `"contended"` (the lock was changing hands): the lock is
    busy. Retry later with backoff, or pass a longer timeout.
  - `"unknown"`: the holder could not be proven dead. It may be busy on another host or in
    another container, or dead where only an operator (or a contender with its instance
    ID) can release it. Retry within the budget for a busy lock, then escalate to an
    operator or an alert.
  - `"dead"`: the holder was proven dead but its lock was not reclaimed; the message says
    why. If this caller already passed `reclaim_dead=True` and the timeout came first, a
    retry reclaims it. Otherwise (`reclaim_dead=False`, or permission denied) escalate to
    an operator. Never switch `reclaim_dead` on to get past it: a deployment turns
    reclaim off when the proof is not trustworthy there (for example, machines cloned
    with one machine ID), and the proof would then take a live lock.
  - `"invalid"`: the lock path is not a valid lock. Escalate (Operator Recovery, step 2).

  The only automatic routes past a dead holder that cannot be proven dead are an instance
  ID whose contract holds, or a lease, which is a separate design.

## Operator Recovery

When a dead holder cannot be reclaimed automatically (`reclaim_dead=False`; or, unless
the holder shares the contender's instance ID, another host, a container restart, a reboot
under a container, or a machine whose machine ID cannot be read), acquisition fails with
`LockTimeoutError`. Its message, its `holder_token` attribute, and
`<lock_path>/lock_info.json` name the holder and its token. The message and the
`holder_state` attribute say whether the holder is running on this machine (`"running"`:
a live process has its PID and recorded start time, possibly this very process; no
release is needed), was proven dead but not reclaimed (`"dead"`, with the reason), or
could not be proven dead (`"unknown"`, which includes a live process with its PID that
could not be verified as the holder). Every case but a running holder names the release
call.

1. **Valid record, holder gone.** Confirm out of band that the holder process is no
   longer running (the record names its `host` and `pid`), then call
   `release_mkdir_lock(lock_path, token="<token from the record>")`, passing the token of
   the holder you checked, never one re-read at release time (if the lock changed hands
   in between, a fresh read names the successor). It releases only that acquisition: a
   wrong or stale token returns `False` and leaves the lock, and a repeat after success
   returns `False`. Never `rm -r` a lock directory: removing
   `lock_info.json` first leaves an empty directory at `lock_path`, which the next
   acquirer's rename silently replaces, and removing a directory that changed hands after
   you looked deletes a successor's lock.
2. **Unexpected content** (`LockTimeoutError` says the path is not a valid
   `mkdir_lock/v1.0` lock: a foreign or future-major format, a corrupt record, or
   unrelated files). There is no API path, by design. Stop every process that uses the
   lock path, then remove `<lock_path>/` and `.<name>.locktmp/`.
3. **An acquisition that failed after its commit may have happened.** If
   `acquire_mkdir_lock()` raises (for example `EIO` on the commit rename) and cannot
   undo a commit that may have happened, it logs a warning, and the exception carries a
   note naming the token and the `release_mkdir_lock(...)` call that releases it. Other
   processes can also reclaim the lock once the failing process exits.

## Adopting `mkdir_lock` on Existing Lock Paths

A project that already uses lock paths under another protocol (for example bare `mkdir`
locks) must switch each path over in a **non-rolling cutover**: stop every process that
uses the old protocol on a path before the first `mkdir_lock` acquirer runs, and never let
the two protocols share a path.

- On POSIX, acquisition renames before it inspects, so `mkdir_lock` replaces a live
  bare-`mkdir` holder's empty directory and both proceed. On Windows, `os.rename` onto an
  existing directory fails, so the acquirer waits instead.
- In the other direction, a bare-`mkdir` contender cannot `rmdir` the non-empty
  `mkdir_lock` directory; one with age-based reclaim will spin or fail.
- `mkdir_lock` never reclaims a lock directory without a compatible `lock_info.json`, even
  when its owner is dead, and never prunes foreign entries in `.<name>.locktmp/`. A
  leftover old-protocol lock therefore needs the unexpected-content procedure above.

## Comparison Matrix

| Criterion | Lock-Free Layout (Per-Key / Write-Once / Gen Files / Per-Writer Log) | `strif.mkdir_lock` (`mkdir_lock/v1.0`) | Git Lockfiles (`O_CREAT \| O_EXCL` `<target>.lock`) | Naive `mkdir` Lock (Age Reclaim / In-Place `rmdir`) | Kernel Advisory Locks (`flock` / `fcntl` / `LockFileEx`) | Transactional DB or Object-Store CAS |
| --- | --- | --- | --- | --- | --- | --- |
| **Local POSIX (Linux, macOS)** | Atomic replace or no-replace | Atomic 1-syscall staged rename; about 1 ms per cycle | Atomic single-file create and rename commit | Atomic acquire; ABA bug on reclaim | `flock` per-OFD; `fcntl`/`lockf` broken across threads; `/tmp` unlink race | Atomic |
| **Windows (NTFS)** | Retry replace on `EPERM`/`EACCES`/`EBUSY` | Atomic rename; 1s `PermissionError` retry; NTFS junction refusal | Atomic create and rename commit | Needs `PermissionError` retry; cleanup races | `LockFileEx` mandatory byte-range; sharing-violation hazards | Atomic |
| **NFSv3 / NFSv4 / SMB** | Atomic rename (readers retry `ESTALE`/`ENOENT`); avoid shared `O_APPEND` | Server-atomic; lost NFSv3 `RENAME` recovery; no `lockd` | Server-atomic; no `lockd` | Server-atomic acquire; ABA bug on reclaim | Dir fd silently host-local; `nolock` silent; NFSv3 NLM dead-client wedges and hangs; NFSv4 `EBADF` on `O_RDONLY` | Independent of FS |
| **Object-store FUSE (`gcsfuse`, `s3fs`)** | Single-writer ok; cross-mount flush gets `ESTALE` | Unsafe (`rmdir`/rename non-atomic, caches on, no dir `mtime`) | Unsafe (caches on, non-POSIX FUSE semantics) | Unsafe | Silently host-local (`no_flock=1`, `no_lock=1`) | Native (`ifGenerationMatch` / `If-None-Match`) |
| **Multi-thread (same process)** | Safe (distinct keys/writers) | Safe (`rename` excludes threads; per-path release serialization) | Safe (`O_EXCL` excludes threads) | Acquire safe; reclaim ABA fires across threads | `flock` needs separate `open()`; `fcntl`/`lockf` broken | Safe |
| **Sleep / `SIGSTOP` / pause safety** | N/A | Never evicts live holder while machine IDs are unique and instance IDs keep their contract (scoped dead-PID only), or with `reclaim_dead=False` | Never evicts live holder (operator clears) | Evicts live holder on age; displaced release deletes successor | Kernel-held locally; NFSv4 lease expiry can revoke | Timed leases require fencing |
| **ABA stale-reclaim safety** | N/A | Non-empty `stale-<token>` tombstones and `guard-<id>` hazard pointers in `.<name>.locktmp/` | No automatic reclaim | Vulnerable (reproduced two-holder race) | Kernel-managed on crash (except NFSv3 client orphan) | Generation / version CAS |
| **Multi-file critical sections** | Needs generation coordination | Full mutual exclusion | Single target file per lockfile | Broken under stale reclaim | Only on verified fixed local regular file | Full ACID / CAS |
| **Several users sharing one lock** | Per-writer files avoid the question | Same user, or shared group with umask `002` on a setgid, non-sticky directory; sticky directories unsuitable | Depends on directory permissions | Depends on directory permissions | `flock` needs read access only; `fcntl` write locks need write access | Database or bucket permissions |

## Verification Boundary

Claims in this document fall into two evidence categories:

- **Live-executed in CI and local test runs:** Linux (ext4, Python 3.11–3.15), macOS
  (APFS, Python 3.11 and 3.14, including `clang` ABI verification of
  `struct proc_bsdinfo` size and field offsets), and Windows (NTFS, Python 3.11 and
  3.14). The suite in [`tests/test_mkdir_locking.py`](../tests/test_mkdir_locking.py) runs
  multi-thread and multi-process counter oracles, real dead-owner reclaim, fork
  behavior, and deterministic fault injection for every error path described in Part 2.
- **Designed for, but not live-executed against, network mounts:** NFSv3, NFSv4, SMB,
  and `gcsfuse`. Their behavior here comes from primary source code, RFCs, and protocol
  documentation, and lost NFSv3 `RENAME` replies, NFS close-time flush errors, `ESTALE`,
  and SMB-style `EACCES` on a contended rename are covered by fault injection rather than
  by live mounts. Two SMB cases are inferred from server and client source, not observed:
  a Windows-semantics server may report a rename onto an existing directory as
  `STATUS_ACCESS_DENIED`, and Samba refuses to rename a directory that has a file open
  below it (a waiter reading `lock_info.json`), which a Linux client surfaces as `EACCES`
  (or `EBUSY` for a sharing violation). The protocol therefore classifies `EACCES`,
  `EPERM`, and `EBUSY` from the commit rename by inspecting `lock_path`, and retries them
  on release for a bounded time. One NFSv4 case is likewise inferred from the Linux
  client: a waiter may see a cached negative lookup of a held lock until the directory's
  attributes expire, so a waiter sleeps after a second `absent` in a row instead of
  retrying at once. Running the test suite with its temporary directory on loopback NFS
  (v3 and v4) and SMB mounts, including these cases, is the outstanding step.
- **Exercised by fault injection or locally only:** PID and time namespaces, a `/proc`
  from another PID namespace, earlier-boot owners, and same-named machines are covered
  by tests that substitute the namespace, boot, and machine identifiers. Where the test
  process may create namespaces (`unshare`, as root or through an unprivileged user
  namespace; the tests skip elsewhere), a holder and a contender also run in a real
  fresh PID namespace and in the initial one, with a bind-mounted machine ID and boot
  ID, so the contender looks like a second host built from the same image, and a
  contender in a second fresh PID namespace stands in for a restarted container, with
  equal, different, and missing instance IDs. CI's Linux jobs lift Ubuntu's AppArmor
  restriction on unprivileged user namespaces and set `STRIF_REQUIRE_NAMESPACE_TESTS=1`,
  which turns these skips into failures. CI does not run on cloned machines. CI reads
  the real machine identifier on all three platforms and compares it with an independent
  reader (`/etc/machine-id`, `ioreg`, `reg query`). Cross-user behavior (sticky,
  world-writable, and shared-group setgid directories with two user IDs) was run locally
  in a private mount namespace; CI runs as one user.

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
  - `include/linux/proc_ns.h` (`PROC_PID_INIT_INO`) and `include/uapi/linux/nsfs.h`
    (`PID_NS_INIT_INO`, 0xEFFFFFFC): the fixed inode number of the initial PID namespace
  - [RFC 1813: NFS Version 3 Protocol Specification (§3.3.14 `RENAME`, §4.5 Duplicate Request Cache / `MKDIR`)](https://www.rfc-editor.org/rfc/rfc1813)
  - [RFC 7530: NFS Version 4 Protocol (§16.27 `RENAME`)](https://www.rfc-editor.org/rfc/rfc7530)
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
    (`os.fsync()` calls `_commit()` on Windows)
  - Microsoft UCRT `_commit()` (`lowio/commit.cpp` in the Windows SDK's UCRT sources):
    a failed `FlushFileBuffers` sets `errno` to `EBADF` and keeps the Win32 error in
    `_doserrno`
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

Tokens and sidecar IDs use `strif`’s timestamped base36 format:

```text
<YYYYMMDD>T<HHMMSS>Z-<ffffff>-<base36>
```

- Timestamp: fixed-width UTC `YYYYMMDDTHHMMSSZ` plus a 6-digit microsecond `ffffff`.
- Random suffix: 96 bits from a cryptographically secure source, encoded in lowercase
  base36 `[0-9a-z]` (1–19 characters when generated).
- **Normative grammar** for every `token`, `target_token`, and sidecar ID:
  `^[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-z]{1,24}$`. Writers must generate tokens in this
  form. Readers treat a record whose `token` or `target_token` does not match as
  unexpected (never reclaimed, never released through the API). Sidecar entries match
  `^(stage|stale|clean|guard)-<id>$` with `<id>` in the same grammar; any other entry in
  `.<name>.locktmp/` is foreign and is never touched.

**Text.** A text value is a string of at most 255 Unicode code points that contains none
of these: U+0000–U+001F, U+007F–U+009F, U+D800–U+DFFF (surrogates, which JSON can
encode as `\ud800` escapes), U+061C, U+200E, U+200F, U+2028, U+2029, U+202A–U+202E, and
U+2066–U+2069 (controls, line and paragraph separators, and bidirectional controls). Every
other code point, assigned or not, is allowed, so the rule does not depend on a Unicode
version, and text that reaches a terminal cannot move the cursor or reorder the line.

**Lock names.** The final component of `lock_path` (`<name>`, recorded as `lock_name`) is
non-empty text, not `.` or `..`, containing no `/` or `\`, and not shaped like an
administration directory: a name that starts with `.` and ends with `.locktmp` in any
letter case, which would alias another lock's `.<name>.locktmp/` on a case-insensitive
volume. The comparison maps `A`–`Z` to `a`–`z` and U+212A KELVIN SIGN to `k` (the one
other code point whose Unicode case folding lands in `.locktmp`), so `.x.LOCKTMP` is
reserved too. Acquisition and release reject any other name with
`ValueError`, so every name that can be written can also be read back. On a filesystem
with `NAME_MAX = 255` bytes, the encoded name must also fit in `NAME_MAX - 9` bytes.

## JSON Schemas (`<= 64 KiB` UTF-8)

Both record types are JSON objects. All keys listed below are **required**; unknown keys
are ignored (for `mkdir_lock/v1.x` forward compatibility). A record that fails any rule is
**unexpected**: it is never reclaimed, pruned, released through the API, or overwritten,
and acquisition reports it in `LockTimeoutError`. Text fields follow the text rule
above.

### `owner` (embedded in both record types)

| Field | Type | Definition |
| --- | --- | --- |
| `pid` | `int` in `[1, 2**32 - 1]` | The owning process's ID (`getpid()`). |
| `host` | text (may be empty) | The machine's network node name: `uname().nodename` on POSIX, the computer name on Windows (what Python's `platform.node()` returns). An empty host is valid but never in local scope. |
| `machine_id` | non-empty text or `null` | A keyed hash of the machine's identifier (derivation below); `null` if no identifier can be read. |
| `boot_id` | non-empty text or `null` | Identifies the current OS boot. Linux: the contents of `/proc/sys/kernel/random/boot_id`, stripped: a UUID in lower-case hexadecimal, hyphenated 8-4-4-4-12 (36 characters). macOS: `sysctl kern.bootsessionuuid`, the same layout in upper case, or else `boot:<kern.boottime seconds>`. Windows: `boot:<int(now - GetTickCount64() / 1000)>` (Unix seconds), recorded for diagnosis only (rule 6 does not compare it on Windows). `null` if unavailable. A writer records the kernel's text exactly: one that gets the boot UUID another way writes it in this form, or records `null` (`sd_id128_get_boot()` returns 16 bytes, which `sd_id128_to_uuid_string()`, in systemd 251 and later, formats in this form, while `sd_id128_to_string()` gives 32 hex digits without hyphens; a UUID library can change the case). Rule 6.2 takes no other form as an exact boot ID. |
| `pidns` | non-empty text or `null` | Linux: the target of `readlink("/proc/self/ns/pid")` (such as `pid:[4026531836]`), recorded only when `/proc` belongs to the process's own PID namespace (see below). `null` on other platforms or if unavailable. |
| `timens` | non-empty text or `null` | Linux: the target of `readlink("/proc/self/ns/time")` (such as `time:[4026531834]`). `null` on other platforms and on kernels without time namespaces. |
| `instance_id` | non-empty text or `null` | The writer's instance ID: the name a deployment assigns to the place or role the writer runs as, under the contract of Instance IDs in Part 1, recorded exactly as given; `null` when none is set. IDs compare exactly, code point by code point, with no trimming, case folding, or Unicode normalization. Writers never record a blank ID or one with an unexpanded `$(NAME)` or `${NAME}` reference (Instance IDs); readers accept any text here. strif takes the ID from its `instance_id=` argument, or else from the `STRIF_LOCK_INSTANCE_ID` environment variable (empty means none): that variable is strif's API convention, and other implementations that share lock directories with strif should read the same variable the same way, so that one deployment setting reaches every process. |
| `create_time` | finite number `> 0`, or `null` | The process's start time in Unix seconds. Linux: `btime` from `/proc/stat` plus `start_ticks / sysconf(_SC_CLK_TCK)`. macOS: `pbi_start_tvsec + pbi_start_tvusec / 1e6` from `proc_pidinfo(PROC_PIDTBSDINFO)`. Windows: the creation time from `GetProcessTimes`, converted from FILETIME. |
| `start_ticks` | `int >= 0`, or `null` | Linux only: field 22 (`starttime`) of `/proc/<pid>/stat`, in clock ticks since boot as seen from the writer's time namespace. `null` elsewhere. |

A writer records every field so that its own reader accepts it: a node name that fails
the text rule is recorded as `""` (never in local scope), and any other value that fails
its rule as `null`, except an invalid instance ID, which the caller chose: the call
fails (`ValueError`) before anything is written. A writer must record `null` for
`create_time` or `start_ticks` whenever it cannot compute the value exactly as defined
(for `create_time`, within one second of the true start). An imprecise non-null value
can make a live owner look recycled to a reader that applies the liveness rules below.

**`machine_id` derivation.** The raw machine identifier is never stored: machine-id(5)
asks that it be kept confidential, and on macOS it is the hardware UUID. A writer reads
the identifier as bytes, strips surrounding whitespace, and records the first 32
lowercase hex digits of HMAC-SHA256 keyed by those bytes over the ASCII message
`strif.mkdir_lock/v1.0 machine_id`. This is modeled on systemd's
`sd_id128_get_machine_app_specific` but does not equal it: systemd keys the HMAC with the
16 bytes the machine ID encodes and sets UUID version bits in the result, while this
derivation keys it with the identifier's text as read (on Linux, 32 ASCII hex digits)
and sets none, so `systemd-id128 machine-id --app-specific=...` gives a different value.
The test vectors below are normative. The identifier is:

- Linux: `/etc/machine-id`, or else `/var/lib/dbus/machine-id`, each used only if it is
  32 lowercase hex digits and not all zeros (a machine ID that is not yet initialized is
  skipped).
- macOS: the hardware UUID (`IOPlatformUUID`, as returned by `gethostuuid()`) written as
  an uppercase hyphenated UUID, such as `B5C3A1E2-7F4D-4E21-9A6B-3C8D2E1F0A9B`.
- Windows: the `MachineGuid` value of `HKLM\SOFTWARE\Microsoft\Cryptography` in the
  64-bit registry view, encoded as UTF-8.

For example, the identifier `0123456789abcdef0123456789abcdef` gives
`5a9a182042c56695cf713a69f79b8cd2`, and `B5C3A1E2-7F4D-4E21-9A6B-3C8D2E1F0A9B` gives
`fd8f00f2013789e0b3f44fe997729a41`. Two implementations on one machine that derive
different values see each other's owners as unknown, which fails closed.

On Linux, `/proc` belongs to the process's own PID namespace when the `NStgid:` line of
`/proc/self/status` lists exactly one PID, equal to `getpid()` (on kernels without
`NStgid`, when `readlink("/proc/self")` equals `getpid()`). Otherwise, as after
`unshare --pid --fork` without a new `/proc` mount, `/proc/<pid>` describes processes of
another namespace: a writer records `pidns`, `create_time`, and `start_ticks` as `null`,
and a reader treats every owner as unknown.

### `lock_info.json` (inside `<name>/`, `stage-<id>/`, `stale-<token>/`, `clean-<id>/`)

```json
{
  "format": "mkdir_lock/v1.0",
  "lock_name": "index.lock",
  "token": "20261219T143012Z-481920-k8f2x9q1m0v7c3b5p4n",
  "owner": {
    "pid": 12345,
    "host": "worker-01.example",
    "machine_id": "5a9a182042c56695cf713a69f79b8cd2",
    "boot_id": "550e8400-e29b-41d4-a716-446655440000",
    "pidns": "pid:[4026531836]",
    "timens": "time:[4026531834]",
    "instance_id": "worker-01",
    "create_time": 1766154600.125,
    "start_ticks": 987654
  }
}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `format` | `str` | Self-identifying wire format (`"mkdir_lock/v1.0"`; see Format Versioning). |
| `lock_name` | lock name | Basename of `lock_path` at acquisition time. |
| `token` | token | Unique per-acquisition token in the normative grammar. Its timestamp is when the record was staged. |
| `owner` | `object` | The owner identity above. |

The record carries no acquisition time: a waiter stages once and may commit much later.
The lock directory's `mtime` is refreshed at commit (best effort), so it normally shows
the acquisition time; it is refreshed again before each release or reclaim rename, so
after a failed or retried release it shows the time of that attempt.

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
    "machine_id": "5a9a182042c56695cf713a69f79b8cd2",
    "boot_id": "550e8400-e29b-41d4-a716-446655440000",
    "pidns": "pid:[4026531836]",
    "timens": "time:[4026531834]",
    "instance_id": "worker-01",
    "create_time": 1766154605.5,
    "start_ticks": 988100
  }
}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `format` | `str` | As for `lock_info.json`. |
| `kind` | `str` | Exactly `"reclaim_guard"`. |
| `lock_name` | lock name | Basename of the protected lock. |
| `target_token` | token | Token of the lock generation this guard protects. |
| `owner` | `object` | Identity of the process holding the guard. |

A guard is created with `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC` as
`.<name>.locktmp/clean-<id>` and published atomically by `rename()` to
`.<name>.locktmp/guard-<id>`.

## Normative Protocol Rules

### 1. Path Anchoring and `.<name>.locktmp/` Lifecycle

- Reject empty paths, raw trailing `.` or `..` components, and invalid lock names
  before normalization.
- Anchor a relative path against the working directory at call time without resolving a
  final symlink, so `chdir()` inside a critical section cannot strand the release, and a
  symlink planted at `lock_path` raises `NotADirectoryError`.
- Create `<parent>/.<name>.locktmp` as a real directory on demand. If it exists as a
  symlink, NTFS reparse point or junction, or non-directory, raise `NotADirectoryError`.
- Creating an entry inside `.<name>.locktmp/` retries `ENOENT`, `EINVAL` (the macOS APFS
  unlinked-parent window), `ESTALE` (NFS), and Windows transient `PermissionError`
  (`STATUS_DELETE_PENDING`) a bounded number of times (64, with brief backoff) to
  tolerate a concurrent `rmdir` of the empty directory. Once any entry exists inside,
  the directory cannot be removed by `rmdir`.
- Every exit path tries to remove `.<name>.locktmp/` with `rmdir` (after verifying it is a
  real directory), ignoring `ENOTEMPTY` and `ENOENT`.

### 2. Acquire

1. If the parent of `lock_path` does not exist, raise `FileNotFoundError`, unless the
   caller asked to create parents.
2. Generate a token and stage `.<name>.locktmp/stage-<token>/lock_info.json`. Flush the
   record and, on POSIX, then the stage directory, so the record is durable before the
   commit can be. POSIX flushes with `fsync()` and ignores `EINVAL`, `ENOTSUP`,
   `EOPNOTSUPP`, and `ENOSYS` (no `fsync` support). Windows calls `FlushFileBuffers` on
   the file's handle and ignores `ERROR_INVALID_FUNCTION` and `ERROR_NOT_SUPPORTED` (a
   volume or redirector that does not implement flushing); it does not rely on the C
   runtime's `_commit()` (Python's `os.fsync()` there), which reports every flush
   failure as `EBADF`, and falls back to it only when `ctypes` is unavailable. Any other
   flush error fails the acquisition. Detach the file descriptor before `close()` so an
   NFS flush error on `close()` is reported once and never masked by a second `close()`.
   Record the stage directory's `(dev, ino)` with `lstat`. On POSIX, a `PermissionError`
   here is raised with the same-user precondition in its message. If the stage vanishes
   while it is being built (`ENOENT` from creating the stage directory or its record, or
   from the `lstat`: pruned during a pause longer than the retention period), or creating
   either reports `EEXIST` (a retransmitted NFS `MKDIR` or exclusive create whose first
   reply was lost; the empty directory is removed), stage again under a fresh token
   while the parent exists, or raise `LockTimeoutError` once the deadline has passed.
   Only those steps can report a vanished stage: an error from a flush or from `close()`
   fails the acquisition whatever its code (on Windows, CPython reports some Win32 flush
   errors, such as `ERROR_BAD_NETPATH`, as `FileNotFoundError`).
3. Publish with `rename(stage_dir, lock_path)` (on Windows, retrying a transient
   `PermissionError` until the deadline):
   - **Success:** refresh `lock_path`'s `mtime`, prune expired sidecars (rule 5) with
     retention `timeout + 300` seconds (acting on no liveness inference when
     `reclaim_dead=False`), try to remove an empty
     `.<name>.locktmp/`, and return a handle bound to `(lock_path, token, dev, ino, pid)`.
     If anything interrupts these post-commit steps, release the new handle before
     re-raising.
   - **`ENOENT`** (a lost NFSv3 `RENAME` reply, or the stage was pruned): if the stage
     directory still exists, re-raise. Otherwise inspect `lock_path` strictly
     (propagating `EIO`, `ESTALE`, and other read errors so the cleanup below runs). If
     it holds a valid record with our token and our staged `(dev, ino)`, the commit
     happened: finish as on success. If it holds our staged `(dev, ino)` but the record
     is inconclusive (for example one transient `ENOENT` opening `lock_info.json`),
     re-inspect a bounded number of times; if it stays inconclusive, raise `OSError` and
     let the cleanup below reconcile. Otherwise (absent, or another lock), discard the
     stage and, if time remains, stage again.
   - **`EACCES`, `EPERM`, or `EBUSY` on POSIX** (a sticky directory, or an SMB server
     that reports a contended rename as access denied or a sharing violation): inspect
     `lock_path` rather than trusting the errno. Our own committed record means success.
     An absent lock path is retried once, then the error is raised with the same-user
     precondition. A `PermissionError` onto a lock directory owned by another user
     (compared with the owner of our own stage directory, so a mount that reports one
     owner for every file stays on the same-user path) is raised at once with the
     same-user precondition: this user may not replace that lock, and waiting would only
     keep our `.<name>.locktmp/` in its holder's way. Any other state is contention, and
     the denial is named in the eventual `LockTimeoutError`.
   - **`ENOTDIR`** (a non-directory at `lock_path`): the rename cannot have committed;
     raise `NotADirectoryError` without the cleanup below.
   - **Contention** (`EEXIST`, `ENOTEMPTY`): inspect `lock_path`.
     - Absent: retry at once the first time; if it is absent again on the next attempt
       (for example a cached negative lookup on NFSv4), sleep as below before retrying.
     - On POSIX, a valid lock directory owned by another user whose owner could not
       write into `.<name>.locktmp/` (not root, not its owner, not group-writable with
       the lock's group, not writable by everyone): raise `PermissionError` at once with
       the
       same-user precondition, so this waiter never blocks that holder's release.
     - Not a directory (or a symlink): raise `NotADirectoryError` at once.
     - Unexpected record: fail closed; never reclaim.
     - Valid record whose owner is proven dead (rule 6) and `reclaim_dead=True`:
       quarantine it (rule 4). If quarantine fails, prune expired sidecars at most once
       per second and retry the quarantine once if pruning removed an entry. A
       permission failure on another user's lock is logged once at `WARNING` with the
       same-user precondition; on this user's lock it is transient and retried at the
       next poll.
       After the deadline, allow at most one more attempt following a successful
       quarantine, so `timeout=0` never spins.
     - Otherwise, if the deadline has passed, raise `LockTimeoutError` naming the
       holder's PID, host, token, and age, and the operator command; else sleep
       `poll_interval × U(0.5, 1.5)` (capped at the time remaining) and retry.
   - **Any other error or an interrupt** (`EIO`, `KeyboardInterrupt`): the rename may
     have committed. Release exactly our `(token, dev, ino)` (rule 3), retrying a bounded
     number of times, and re-raise. A commit that did not happen leaves any other holder
     undisturbed. If every attempt fails, log a warning and add a note to the exception
     naming the token and the operator call that releases it.
4. While waiting, refresh the stage directory's `mtime` every 75 seconds (a quarter of
   the 300-second retention) so pruners never treat an active waiter's stage as
   abandoned.

### 3. Release

Every release, whether by the owning process through its handle or by an operator with
`release_mkdir_lock(lock_path, token=...)`, runs one protocol, serialized per path within
the local process. The token is required and must match the normative grammar
(`ValueError` otherwise). A handle may be released only in the process that acquired it
(`RuntimeError` in any other process, including a forked child).

1. Inspect `lock_path` strictly. Return `False` if it is absent or holds a different
   token, or (for a handle) a different `(dev, ino)`. Raise `NotADirectoryError` if it
   is not a directory. Raise `OSError` on I/O errors (`EIO`, `EACCES`, `EROFS`,
   `ESTALE`) and on an unexpected record at the expected inode. On POSIX, a
   `PermissionError` that outlasts the retries below is raised with the same-user
   precondition.
2. Publish `.<name>.locktmp/guard-<id>` naming `target_token`. `EACCES`, `EPERM`, and
   `EBUSY` may last only a moment (another user's short-lived `.<name>.locktmp/`, or an
   SMB sharing conflict), so retry them for up to one second, re-inspecting each time
   and returning `False` if the lock is no longer ours.
3. Until the guard is unlinked (in all cases, followed by an attempt to remove an empty
   `.<name>.locktmp/`):
   - Re-inspect and re-verify the token and inode.
   - Refresh `lock_path`'s `mtime` so `stale-<token>` is never born expired.
   - `rename(lock_path, .<name>.locktmp/stale-<token>)`, retrying `EACCES`, `EPERM`, and
     `EBUSY` (on every platform) for up to one second with full re-inspection each
     time:
     - `ENOENT`: re-inspect. If the lock is still ours, `.<name>.locktmp/` vanished
       under the release: raise `OSError` (the lock stays held and the release can be
       retried). If `stale-<token>` holds our token and `(dev, ino)`, our rename
       committed and only its reply was lost (NFSv3, NFSv4.0): continue below.
       Otherwise return `False`.
     - `EEXIST`/`ENOTEMPTY`: re-inspect; if the lock is no longer ours, return `False`
       (a concurrent releaser or reclaimer moved this generation); otherwise re-raise.
   - Refresh the tombstone's `mtime`.
   - Still holding the guard, scan `.<name>.locktmp/` for other guards (rule 5), acting
     on no liveness inference: every other valid guard naming this token blocks, even
     one whose owner looks dead. If none blocks this token, detach `stale-<token>` to
     `clean-<id>` and remove it, leaving no tombstone. Otherwise keep `stale-<token>` so
     a delayed actor collides on it; retention pruning removes it later.
   - Return `True`.

**Context manager.** `mkdir_lock()` yields the handle. On a normal exit from the block, a
release `OSError` propagates (a stranded lock is never hidden), and a `False` release
raises `LockLostError`. If the block raised, either condition is logged as a warning and
the block's exception propagates. If the handle's `release()` already released the lock
inside the block, the block's exit does nothing more. In a process other than the
acquirer, the block's exit does nothing.

### 4. Dead-Owner Quarantine (`reclaim_dead=True`)

1. Publish `.<name>.locktmp/guard-<id>` naming the dead owner's token. On POSIX, a
   `PermissionError` here or below is reported as a denial when the lock directory
   belongs to another user than the caller's stage directory, and otherwise (like
   `EBUSY`) as a failure that the next poll retries.
2. Until the guard is unlinked:
   - Re-inspect `lock_path` strictly and verify the token and `(dev, ino)`.
   - Refresh `lock_path`'s `mtime` before renaming. `ESTALE` is a failure, never
     absence.
   - `rename(lock_path, .<name>.locktmp/stale-<token>)`, retrying a Windows transient
     `PermissionError` until the deadline with full re-inspection.
   - On success, refresh the tombstone's `mtime`: quarantined. On `EEXIST` or another
     error: failed.

### 5. Sidecar Verification and Hazard-Protected Pruning

1. List `.<name>.locktmp/` without following symlinks or NTFS reparse points. Never
   scan `<parent>`.
2. Consider only sidecar entries in the normative grammar whose age, measured against
   the filesystem's clock, exceeds the retention period.
3. Before changing any sidecar directory, and again after detaching it to `clean-<id>`,
   require that it contains only `lock_info.json` (or nothing, for `stage-*` and
   `clean-*`; an empty `stale-*` is skipped), that the record is valid (Part 2 schemas)
   with a compatible format, that its `lock_name` matches this lock (exactly, or as an
   `lstat`-verified alias of `.<name>.locktmp` on case-insensitive or
   Unicode-normalizing volumes), and that its token equals the entry's suffix (for
   `stage-*` and `stale-*`). A sidecar directory whose only entry is a zero-length
   regular `lock_info.json` is abandoned (its writer died between creating and writing
   the file, or an unclean shutdown lost the data of a renamed record) and is pruned like
   a valid one. Leave anything else untouched.
4. Detach an expired `stage-*` or `stale-*` to a fresh `clean-<id>` with `rename()`
   before unlinking `lock_info.json`.
5. An expired `clean-<id>` regular file is a guard (or filesystem clock probe) being
   written: unlink it if it is zero-length (an abandoned write), or if it holds a valid
   guard whose owner is proven dead (rule 6) and the caller did not pass
   `reclaim_dead=False`. An expired zero-length `guard-<id>` is unlinked too: no writer
   publishes one, so it is a leftover of an unclean shutdown. Leave any other file
   untouched.
6. Before pruning an expired `stale-<T>`, scan every `guard-*`:
   - A valid guard blocks its `target_token` unless its owner is proven dead (rule 6), in
     which case the pruner may remove it. A caller that passed `reclaim_dead=False`
     treats every valid guard as live: it blocks, and it is never removed.
   - A guard that cannot be read (an I/O error such as `EIO` or `ESTALE`) blocks
     everything.
   - A guard whose content is invalid (wrong type, oversized, unparsable, or failing the
     schema) blocks everything while its `mtime` is within the retention period, and is
     ignored once it is older. Non-empty invalid guards are never deleted. During a
     release, the tombstone's freshly refreshed `mtime` serves as the filesystem's
     current time for this cutoff, with a retention period of 300 seconds.
   - If nothing blocks `T`, publish a guard for `T`, scan again excluding it, and if
     still unblocked, detach and remove `stale-<T>`; then unlink the guard and try to
     remove an empty `.<name>.locktmp/`.

### 6. Scoped Process Liveness

A reader decides whether a valid owner is **alive**, **dead** (strictly proven), or
**unknown**; only dead permits reclaiming. The rules, in order:

1. **Scope.** The owner is in local scope only if it shares the reader's place: both
   `instance_id` values are non-null and exactly equal (owner schema), or `host` is
   non-empty and equals the local node name and the `machine_id` values are equal (two
   `null` values are equal).
   It must also share the reader's PID namespace and boot: the `pidns` values match, both
   `boot_id` values are non-null and equal (two `boot:<seconds>` values also match within
   ±5 seconds), and on Linux the `timens` values are equal (`start_ticks` is reported
   relative to the reader's time namespace). On Linux both `pidns` values must be
   non-null and equal, which also requires the reader's `/proc` to belong to its own PID
   namespace (Part 2 owner schema); elsewhere both are `null`. On Windows, which has no
   exact boot ID, `boot_id` is not compared, and a scope by host name also needs both
   `machine_id` values non-null: process creation times there are absolute, so a PID
   reused after a reboot or a clock step shows a later start (rule 4). An owner out of
   scope is unknown, unless rule 2 proves it dead.
2. **Earlier run or boot.** If both `instance_id` values are non-null and exactly
   equal, and either both `boot_id` values are exact boot IDs (defined below) that
   differ or both `pidns` values are non-null and differ, the owner belongs to an earlier run of the
   reader's instance and is dead: by the instance ID contract (Instance IDs, in Part 1),
   processes that hold one ID at the same time share a boot and a PID namespace. Neither
   `host` nor `machine_id` is compared, since a pod can come back on another node.
   Otherwise, if `host` is non-empty and equals the local node name, both
   `machine_id` values are non-null and equal, the `pidns` values match as above and, on
   Linux, name the initial PID namespace, and both `boot_id` values are exact kernel boot
   IDs that differ, the owner ran in an earlier boot of this machine and is dead. A boot
   ID is exact only in the form the platform's kernel reports it (the `boot_id` row of
   the owner schema): on Linux a lower-case hyphenated UUID, on macOS an upper-case one,
   36 characters in the 8-4-4-4-12 layout. A `boot:<seconds>` value (which a clock step
   can move) is never exact, and neither is a boot ID in any other form (another letter
   case, no hyphens, braces, another prefix), which may name this very boot: such a
   mismatch is unknown. The initial PID namespace is the one that
   `readlink("/proc/self/ns/pid")` names `pid:[4026531836]`: the kernel fixes its inode
   number as `PROC_PID_INIT_INO` (`include/linux/proc_ns.h`), 0xEFFFFFFC, which current
   kernels also export to user space as `PID_NS_INIT_INO` in `linux/nsfs.h`. Any other PID
   namespace is numbered when it is created, from numbers the kernel recycles, so an
   equal number on another boot or another host is a coincidence and proves nothing (see
   Containers never reclaim across a reboot, in Part 1). A generic host name
   (`localhost`, `localhost.localdomain`, `localhost6`, `localhost6.localdomain6`, or
   `(none)`, the Linux kernel's node name until something sets one, in any case) never
   qualifies. Any other boot mismatch is unknown.
3. **Process probe.** A PID that does not exist (`ESRCH`), or is a zombie or dead
   (Linux state `X` or `x`, or state `Z` with `num_threads`, field 20, at most 1: a
   thread-group leader that exited while other threads run belongs to a live process;
   macOS `SZOMB`; Windows exit code other than `STILL_ACTIVE`), is dead. A process that
   exists but cannot be inspected (`EPERM`, `ERROR_ACCESS_DENIED`) is alive. A probe
   that fails any other way is unknown. On Linux, `ENOENT` on `/proc/<pid>/stat` falls
   through to `kill(pid, 0)`, so a `/proc` mounted with `hidepid=2` never makes another
   user's live process look dead.
4. **PID reuse.** For a live PID, compare the recorded start with the live process's
   start. A recorded start strictly earlier than the live start proves that the PID was
   reused: dead. A recorded start later than the live start is impossible for the real
   owner (that process has held the PID since before then): unknown. Compare
   `start_ticks` exactly when both are known; otherwise compare `create_time` with a
   tolerance of one second in each direction (earlier by more than one second is dead,
   later by more than one second is unknown); otherwise alive.

Implementation notes: the standard library suffices on all three platforms, with
`ctypes` loaded lazily so `import strif` works without `_ctypes`. macOS reads
`struct proc_bsdinfo` (136 bytes; `pbi_status` at byte 4, start time at bytes 120–135).
Windows uses `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`, `GetExitCodeProcess`, and
`GetProcessTimes`, and never calls Python's `os.kill(pid, 0)`, which CPython maps to
`GenerateConsoleCtrlEvent(CTRL_C_EVENT)`.

### 7. Error and Adversarial Boundary Semantics

- **Component length:** `.<name>.locktmp` adds 9 bytes; a name longer than
  `NAME_MAX - 9` fails with `ENAMETOOLONG` at acquisition before anything is published.
- **Symlinks, NTFS junctions, and FIFOs:** POSIX opens `lock_path`, `.<name>.locktmp/`,
  `lock_info.json`, and `guard-*` with `O_NOFOLLOW | O_CLOEXEC` (and `O_NONBLOCK` for
  files, checking `S_ISREG` before reading so a planted FIFO never blocks, even with
  `timeout=0`). Windows checks `S_ISLNK`, `st_reparse_tag`, and
  `FILE_ATTRIBUTE_REPARSE_POINT`.
- **`ESTALE` fails closed:** when reading guards or listing `.<name>.locktmp/`, only
  `ENOENT` means absence; `ESTALE` and every other read error block pruning. Refreshing
  a dead lock's `mtime` before quarantine treats `ESTALE` as failure, never absence.
- **Malformed records fail closed:** a record that is not a JSON object, exceeds 64 KiB,
  nests deeply, contains integers too large to convert, or fails the schema is
  unexpected and stays on disk untouched. Text that reaches an error message passes the
  text rule (no controls, separators, or bidirectional controls) and is shortened.
- **Exceptions:** `LockTimeoutError` and `LockLostError` inherit from `RuntimeError`, not
  `OSError`, so `except OSError:` handlers never swallow a timeout or a lost lock.
  `LockTimeoutError` carries `lock_path` and `holder_token`; `LockLostError` carries
  `lock_path` and `token`. Both keep these attributes when pickled, so a timeout raised
  in a `multiprocessing` or `concurrent.futures` worker reaches the caller intact.

## Format Versioning and Compatibility

Every `lock_info.json` and `guard-<id>` record carries a `"format"` field matching:

```text
^mkdir_lock/v([1-9][0-9]{0,8})\.([0-9]{1,9})$
```

The current wire format is `"mkdir_lock/v1.0"` (`major = 1, minor = 0`), exported as
`LOCK_FORMAT_VERSION`.

- **Minor versions (`major == 1`, any minor, such as `mkdir_lock/v1.1`):** strictly
  additive. Readers ignore unknown fields; every required field, grammar, and protocol
  rule above stays unchanged. Minor versions interoperate across rolling deployments.
- **Other majors (such as `mkdir_lock/v2.0`) or a missing or unrecognized `"format"`:**
  fail closed everywhere. Inspection reports the lock as unexpected, naming the
  observed format (for example `unsupported lock format 'mkdir_lock/v2.0'`), so it is
  never reclaimed, even with a dead PID, and the mismatch appears in
  `LockTimeoutError`. Pruning leaves such sidecars untouched. A guard with such a format
  is invalid (rule 5): it protects tombstones only while it is younger than the
  retention period. A later major version whose actors may share lock paths with
  `mkdir_lock/v1.x` actors must therefore also publish `mkdir_lock/v1`-valid guards.

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
