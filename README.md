# strif

Strif is a zero-dependency library of 49 string, file, and concurrency utilities for
modern Python (3.11+)—about 2,700 lines of compact core string and atomic-file helpers
plus ~3,880 lines for the hardened cross-platform `mkdir_lock` module (~6,580 lines
total).

It is simply a few functions and tricks that have repeatedly shown value in various
projects. The goal is not to give a comprehensive suite of utilities but simply to
complement the standard libraries and fill in a few gaps.

> [!TIP]
>
> If you’re using strif, you might also want to check out
> [prettyfmt](https://github.com/jlevy/prettyfmt), another small library built on strif
> that has some extra functions for pretty, human-readable outputs for objects, sizes,
> times and dates, etc.

> [!TIP]
>
> Given the rapid rise of supply-chain attacks on Python packages, it’s worth noting this
> repository has **ZERO dependencies**. You can even have your agent review its security
> before you use it.

## Why Use strif (Especially with Coding Agents)

Strif is a simple way to get better Python out of coding agents.
It’s small enough that once you tell an agent to use it, it adopts it consistently—so
you can enforce good habits like atomic file writes, sortable timestamped IDs, and
stable hashing instead of hoping the agent reinvents them correctly each time.
A prompt as simple as this is usually enough:

> Run `uv add strif` and review its docs, then always use it for atomic file writes,
> timestamps and IDs, and similar best practices from now on.

The whole library (all zero-dependency):

- **Atomic file operations** with parent-dir creation and optional backups, so an
  interrupted or crashed run never leaves a partial or corrupt file in its final
  location. See `atomic_output_file()`, `atomic_write_text()`, `atomic_write_bytes()`,
  `copyfile_atomic()`, `copytree_atomic()`, `move_file()`, `move_to_backup()`,
  `copy_to_backup()`, `make_parent_dirs()`, `rmtree_or_file()`, `chmod_native()`.

- **Temporary files and directories** with automatic cleanup and safe file-descriptor
  handling. See `temp_output_file()`, `temp_output_dir()`.

- **Cross-platform file locking (`mkdir_lock`)**: a `flock`-free advisory directory
  mutex for Linux, macOS, and Windows, designed for NFSv3/v4 and SMB mounts too, without
  kernel `lockd` wedges or thread-scoped `fcntl` traps.
  See `mkdir_lock()`, `acquire_mkdir_lock()`, `release_mkdir_lock()`, `MkdirLock`,
  `LockTimeoutError`, `LockLostError`, `LockHolderState`.

- **Random and timestamped IDs** in **base 36** (concise, case-insensitive,
  filename-safe), including UTC ISO-timestamped IDs that sort by creation time.
  See `new_uid()`, `new_timestamped_uid()`, `iso_timestamp()`, `format_iso_timestamp()`,
  `base36_encode()`, `clean_alphanum()`, `clean_alphanum_hash()`.

- **File and string hashing** with hex, base64, base36, and prefixed outputs—good for
  cache keys and deduplication.
  See `Hash`, `hash_string()`, `hash_file()`, `file_mtime_hash()`.

- **An `AtomicVar` type**: a thread-safe variable (an `RLock` around any value) that
  makes correct concurrent access the easy path.

- **String utilities** for replacing or inserting multiple substrings at once, validated
  string templates, and idempotent `str`/`bytes` normalization.
  See `StringTemplate`, `replace_multiple()`, `insert_multiple()`, `ensure_str()`,
  `ensure_bytes()`, `lenb()`.

- **Abbreviate, quote, and parse values** for clean logging, display, and CLI flags.
  See `abbrev_str()`, `abbrev_list()`, `single_line()`, `is_quotable()`,
  `quote_if_needed()`, `is_truthy()`.

That’s all! The core helpers are short and self-contained, and `mkdir_locking` is
documented in full in its docstrings and the
[lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md).

## Installation

```sh
# Use uv
uv add strif
# Or poetry
poetry add strif
# Or pip
pip install strif
```

## Text Abbreviations, Formatting, and Parsing

- **`abbrev_str(string: str, max_len: int | None = 80, indicator: str = '…') -> str`**

  Abbreviates a string and appends an indicator if the content exceeds `max_len`.

- **`abbrev_list(items: Sequence[Any], max_items: int = 10, item_max_len: int | None = 40, joiner: str = ', ', indicator: str = '…') -> str`**

  Shortens each element of a sequence and appends `indicator` if the sequence is
  truncated.

- **`single_line(text: str) -> str`**

  Converts multi-line text into a single line by collapsing whitespace to single spaces.

- **`is_quotable(s: str) -> bool`** and **`quote_if_needed(arg: Any, ...) -> str`**

  Checks whether a string needs quoting and formats strings or `Path` objects for
  display, adding quotes only when needed for clarity (for example, filenames with
  spaces).

- **`is_truthy(value: Any, strict: bool = True) -> bool`**

  Parses common truthy and falsy strings (`"true"`, `"yes"`, `"1"`, `"on"`, `"y"`,
  `"false"`, `"no"`, `"0"`, `"off"`, `"n"`, `""`), booleans, numbers, and non-byte sized
  collections. Raises `ValueError` for unrecognized values (including `bytes`,
  `bytearray`, and `memoryview`) when `strict=True`, or falls back to `bool()` when
  `strict=False`.

## String and Byte Conversions

- **`ensure_str(s: str | bytes | bytearray | memoryview, encoding: str = 'utf-8', errors: str = 'strict') -> str`**

  Idempotently converts `bytes`, `bytearray`, or `memoryview` to `str` using `encoding`
  and `errors`, returning an existing `str` unchanged.

- **`ensure_bytes(s: str | bytes | bytearray | memoryview, encoding: str = 'utf-8', errors: str = 'strict') -> bytes`**

  Idempotently converts `str` (encoding with `encoding` and `errors`), `bytearray`, or
  `memoryview` to immutable `bytes`, returning an existing `bytes` object unchanged.

- **`lenb(s: str, encoding: str = 'utf-8') -> int`**

  Returns the byte length of a string in the specified encoding.

## String Identifiers, Timestamps, and Hashing

> [!TIP]
>
> These functions use [base 36](https://en.wikipedia.org/wiki/Base36). If you need a
> readable, concise identifier, API key format, or hash format, consider base 36. In my
> humble opinion, base 36 IDs are underrated and should be used more often:
>
> - Base 36 is briefer than hex and yet avoids ugly non-alphanumeric characters.
> - Base 36 is case insensitive. If you use identifiers for filenames, you definitely
>   should prefer case-insensitive identifiers because of case-insensitive filesystems
>   (like macOS and Windows).
> - Base 36 is easier to read aloud over the phone for an auth code or to type manually.
> - Base 36 is only `log(64)/log(36) - 1 ≈ 16%` longer than base 64.

- **`new_uid(bits: int = 64) -> str`**

  Generates a random base36 alphanumeric string with at least `bits` of entropy using
  `random.SystemRandom()`.

- **`new_timestamped_uid(bits: int = 32) -> str`**

  Creates a sortable unique ID starting with a fixed-width UTC timestamp, 6-digit
  microseconds, and random base36 suffix.
  *Example*: `20150912T084555Z-378465-43vtwbx`.

- **`iso_timestamp(microseconds: bool = True) -> str`**

  Returns an ISO 8601 timestamp in UTC, e.g. `2015-09-12T08:41:12.397217Z` (with
  microseconds) or `2015-09-12T08:41:12Z` (without).

- **`format_iso_timestamp(datetime_obj: datetime, microseconds: bool = True) -> str`**

  Formats a `datetime` as an ISO 8601 UTC timestamp with a trailing `Z`.

- **`base36_encode(n: int) -> str`**

  Base 36 encodes a non-negative integer.

- **`clean_alphanum(string: str, max_length: int | None = None) -> str`**

  Converts a string to a readable identifier by replacing non-alphanumeric runs with
  underscores.

- **`clean_alphanum_hash(string: str, max_length: int = 64, max_hash_len: int | None = None) -> str`**

  Combines a cleaned alphanumeric prefix with a base36 SHA1 digest (up to 31
  characters), truncating the prefix to stay within `max_length`. If `max_length` is
  shorter than the digest, the full digest is still returned so uniqueness is not
  silently discarded; pass `max_hash_len` to cap the digest length explicitly (trading
  collision resistance for shorter output).

## File Hashing

- **`file_mtime_hash(path: str | Path) -> str`**

  Computes a fast hash from a file’s name, size, and nanosecond modification time
  (`st_mtime_ns`), without reading file contents.
  Useful for fast cache keys.

- **`hash_string(string: str, algorithm: HashAlgorithm | str = 'sha1') -> Hash`** and
  **`hash_file(file_path: str | Path, algorithm: HashAlgorithm | str = 'sha1') -> Hash`**

  Stream-hashes files or strings and returns a frozen `Hash` object exposing `.value`,
  `.hex`, `.base64`, `.base36`, and `.with_prefix`.

## Atomic File Operations with Optional Backups

> [!TIP]
>
> It’s generally good practice when creating files to write to a file with a temporary
> name in the same directory (so it’s on the same filesystem), and atomically rename it to
> its final location once the file is complete. This way, you never leave partial,
> incorrect versions of files at the final path due to interruptions or failures (at
> worst, a leftover temporary file).

- **`atomic_output_file(dest_path: str | Path, make_parents: bool = False, backup_suffix: str | None = None, tmp_suffix: str = '.partial', force: bool = False)`**

  Context manager for publishing files, symlinks, or directories atomically.
  Stages output in the destination directory and renames the completed payload into
  place on clean exit.

- **`atomic_write_text(dest_path: str | Path, text: str, make_parents: bool = False, backup_suffix: str | None = None, encoding: str = 'utf-8', mode: int | None = None) -> None`**
  and
  **`atomic_write_bytes(dest_path: str | Path, data: bytes, make_parents: bool = False, backup_suffix: str | None = None, mode: int | None = None) -> None`**

  Convenience wrappers around `atomic_output_file()` for whole strings or byte buffers,
  with optional permission enforcement (`mode=0o600`, etc.)
  applied before publication.

- **`copyfile_atomic(source_path: str | Path, dest_path: str | Path, make_parents: bool = False, backup_suffix: str | None = None, force: bool = False, preserve_mode: bool = False) -> None`**

  Atomically copies a file while preserving nanosecond timestamps.
  Respects the process umask by default (`preserve_mode=False`); pass
  `preserve_mode=True` to copy source permission bits verbatim.

- **`copytree_atomic(source_path: str | Path, dest_path: str | Path, make_parents: bool = False, backup_suffix: str | None = None, symlinks: bool = False, force: bool = False) -> None`**

  Recursively copies a directory, symlink, or regular file, staging the copy before
  publishing it at `dest_path`.

- **`move_to_backup(path: str | Path, backup_suffix: str | None = '{timestamp}.bak') -> Path | None`**
  and
  **`copy_to_backup(path: str | Path, backup_suffix: str | None = '{timestamp}.bak', symlinks: bool = False) -> Path | None`**

  Moves or atomically copies an existing file, symlink, or directory to a backup path
  and returns the backup `Path` (or `None` if nothing existed or `backup_suffix` is
  `None`). `copy_to_backup()` preserves mode, timestamps, and (on Linux) extended
  attributes and POSIX ACLs consistently for both files and directories.
  It follows symlinks by default (`symlinks=False`) to capture a standalone snapshot;
  pass `symlinks=True` to preserve symlinks as links.

- **`move_file(src_path: str | Path, dest_path: str | Path, keep_backup: bool = True, backup_suffix: str = '{timestamp}.bak') -> None`**

  Moves a file, symlink, or directory to `dest_path`, creating parent directories and
  validating `src_path` before displacing `dest_path`. Same-device moves rename
  directly; cross-device (`EXDEV`) moves stage a complete copy beside `dest_path`
  (preserving mode, timestamps, and Linux extended attributes and POSIX ACLs, and
  handling Windows junctions safely via standard library copy helpers) before committing
  and removing `src_path`. Honors no-clobber semantics when `keep_backup=False`.

- **`make_parent_dirs(path: str | Path, mode: int = 0o777) -> Path`**,
  **`rmtree_or_file(path: str | Path, ignore_errors: bool = False) -> None`**, and
  **`chmod_native(path: str | Path, mode_expression: str, recursive: bool = False) -> None`**

  Helpers for creating parent directories, removing files, symlinks, and directory trees
  uniformly, and invoking POSIX `chmod` safely (with `--` option termination).

### Concurrency, Atomicity, and Metadata Contract

**Guaranteed:**

- **Atomic publication (no partial files):** All atomic write, copy, and move helpers
  stage output beside `dest_path` before publishing, so a partial or half-written
  payload never appears at `dest_path`.
- **Single-writer and concurrent-reader replacement:** Same-device regular-file
  replacement with `backup_suffix=None` (and `force=False` on `atomic_output_file()` and
  `copyfile_atomic()`) replaces `dest_path` with a single `os.replace()`, keeping
  `dest_path` continuously visible to concurrent readers.
- **Safe no-clobber (`keep_backup=False`):** `move_file(..., keep_backup=False)` tries
  native platform no-replace rename first (`renameat2` on Linux, `renameatx_np` on
  macOS, `os.rename` on Windows), then falls back on POSIX to `os.link` (for regular
  files, when available), `os.symlink` (for symlinks), and `os.mkdir` followed by
  `os.rename` (for directories, which introduces a brief empty-directory reservation
  window). If a target already exists, it fails safely rather than overwriting it.
- **Rollback on failed replacement:** Backup preparation completes before `src_path` is
  consumed, and failed publication rolls back displaced targets automatically.
  If a double fault prevents rollback, the raised error identifies the surviving
  recovery paths.

**Limitations and non-goals:**

- **Swap window for backups and directory replacement:** Rotating an existing target to
  `backup_path` (when `backup_suffix` is set) or replacing an existing directory
  (`force=True`) uses a unified rename-first rotation: `dest_path` is briefly absent
  while the prior target is moved aside before the new payload is renamed into place.
- **Cross-device `move_file()` assumes no concurrent writer on `src_path`:** Like
  `mv(1)` and `shutil.move()`, a cross-device move stages a copy beside `dest_path`,
  publishes it, and removes `src_path`; it does not defend against an uncoordinated
  concurrent writer mutating `src_path` during the move.
- **Metadata policy:** `copy_to_backup()` and cross-device `move_file()` preserve mode,
  timestamps, and (on Linux) extended attributes and POSIX ACLs consistently for both
  files and directories.
  `copyfile_atomic()` preserves nanosecond timestamps and defaults to the umask-masked
  source mode (`preserve_mode=False`), or verbatim source mode when
  `preserve_mode=True`.
- **Hidden recovery names and cleanup warnings:** Failed or hard-killed operations may
  leave sibling recovery entries named `.<name>.<uid>.old` (a displaced target or
  backup) or `<name><uid>.partial` (an incomplete staged payload).
  If post-commit cleanup of a displaced entry fails, the operation stays committed and
  emits a `RuntimeWarning` naming the leftover path.
- **Crash durability:** Atomic rename provides atomic visibility to other processes, not
  `fsync` durability across power loss.

For example, it is generally a good idea to wrap an `open()` call with
`atomic_output_file()`:

```python
from strif import atomic_output_file

with atomic_output_file("some-dir/my-final-output.txt", make_parents=True) as temp_target:
    with open(temp_target, "w") as f:
        f.write("some contents")
```

Or, for the common whole-value case, just:

```python
from strif import atomic_write_text

atomic_write_text("some-dir/my-final-output.txt", "some contents", make_parents=True)
```

And this can (and in most cases should) be used in place of `shutil.copyfile` when you
want to replace the destination atomically:

```python
from pathlib import Path

from strif import copyfile_atomic

source_path = Path("source.txt")
source_path.write_text("some contents")
dest_path = Path("some-dir/copied-output.txt")
copyfile_atomic(source_path, dest_path, make_parents=True)
```

Note that unlike `shutil.copyfile`, which writes into an existing destination file,
`copyfile_atomic()` replaces it with a new file.
So the copy takes the source’s mode (masked by the umask), a symlink at the destination
is replaced rather than followed, and other hard links to the old file keep the old
contents. If you rely on the destination’s existing mode, inode, or link target, account
for that difference.

Now if there is some issue during write, the output will instead be at a temporary
location in the same directory (with a name like
`some-dir/my-final-output.txtXXXXX.partial`). This ensures integrity of the file
appearing in the final location.

There are also some handy additional options:

```python
from strif import atomic_output_file

with atomic_output_file(
    "some-dir/my-final-output.txt",
    make_parents=True,
    backup_suffix=".old.{timestamp}",
) as temp_target:
    with open(temp_target, "w") as f:
        f.write("some contents")
```

This creates parent folders as needed (a major convenience).
And if you would have clobbered a previous output, it keeps a backup with a (fixed or
uniquely timestamped) suffix.

Used judiciously, these options can save boilerplate coding and avoid debugging ugly
corner-case failures with zero-length or truncated files.

## Syntax Sugar for Temporary Files

Syntax sugar for auto-deleting temporary files or directories using `with`:

```python
import os
import tempfile

from strif import temp_output_dir, temp_output_file

with temp_output_file("my-scratch.") as (fd, path):
    # Do a bunch of stuff with the opened file descriptor or path, knowing
    # fd is always closed and the file is removed assuming successful termination.
    os.write(fd, b"data")

with temp_output_dir("work-dir.", dir=tempfile.gettempdir()) as work_dir:
    # Create some files in the now-existing path work_dir, and it will be
    # deleted afterwards.
    (work_dir / "item").write_text("data")
```

Note these don’t delete files in case of error, which is usually what you want.
Add `always_clean=True` if you want the temporary file or directory to be removed no
matter what.

`temp_output_file()` owns `fd` and closes it on exit (even on error).
On POSIX, it holds an internal duplicate file descriptor until context exit to verify
open-file-description identity (so closing `fd` early and reopening even the same path
will not close the new handle); because that duplicate stays open until exit, each
context uses two descriptors and closing `fd` inside the block does not release `flock`
locks or unlinked disk space until exit.
On Windows, it guards against different-file FD reuse via `samestat`. Use `path` or
`os.dup(fd)` if you need an independently owned descriptor.

## File Locking (`mkdir_lock`)

An advisory directory mutex built on one atomic directory rename, for local filesystems
on Linux, macOS, and Windows, and designed for NFSv3/v4 and SMB mounts (see the
verification boundary below):

- **`mkdir_lock(lock_path, *, timeout=30.0, poll_interval=0.05, reclaim_dead=True,
  make_parents=False, fsync=False)`**

  Context manager that holds an exclusive lock at `lock_path` and yields its
  `MkdirLock`. The parent directory must exist unless `make_parents=True`, as with
  `atomic_output_file()`. It implements the `strif` Directory Lock Format and Protocol
  (`mkdir_lock/v1.0`): it stages `owner-<token>.json` inside an ephemeral
  `.<name>.locktmp/stage-<token>/` directory, optionally flushes it when `fsync=True`,
  publishes it to `lock_path` in one atomic `os.rename()`, and removes
  `.<name>.locktmp/` whenever it is empty.
  Release and dead-owner reclaim retire `<lock_path>/owner-<token>.json` atomically to
  `.<name>.locktmp/retire-<attempt_id>.json`, remove `<lock_path>` if empty, unlink the
  receipt, and remove `.<name>.locktmp/` if empty.
  With `reclaim_dead=True` (the default), a holder proven dead on this machine and in
  the same PID namespace (in this boot, or on macOS and Linux’s initial PID namespace in
  an earlier boot) is reclaimed; live, remote, and ambiguous holders are never evicted
  by age. Pass `reclaim_dead=False` for Git-style operator-only mode, which performs no
  liveness inference. Calling the yielded lock’s `release()` early inside the block (or
  from a same-thread signal handler) ends the critical section cleanly without a
  duplicate release or spurious `LockLostError`. On normal exit from the block, a
  release `OSError` propagates so a stranded lock is never hidden, and an externally
  lost lock raises `LockLostError`, because the critical section may not have been
  exclusive. If the body raised, its exception propagates and either condition is logged
  as a warning.

- **`acquire_mkdir_lock(...) -> MkdirLock`** and **`release_mkdir_lock(lock_path, *,
  token)`**

  The split API. `MkdirLock.release()` releases only its own acquisition (bound to its
  token, inode, and process), returns `False` if the lock was no longer held, and can be
  retried after a transient `OSError` without risking a successor’s lock.
  `release_mkdir_lock()` requires the holder’s token; it is the operator path for a lock
  whose holder is gone.
  Acquisition raises `LockTimeoutError` (with `.lock_path`, `.holder_token`, and
  `.holder_state: LockHolderState`) if the lock stays held past `timeout`, and
  `NotADirectoryError` at once if `lock_path` is a symlink, NTFS junction or reparse
  point, or regular file.

- **Exports and constants:** Top-level `strif` exports the seven runtime locking symbols
  (`mkdir_lock`, `acquire_mkdir_lock`, `release_mkdir_lock`, `MkdirLock`,
  `LockTimeoutError`, `LockLostError`, and `LockHolderState`). Protocol constants live
  on `strif.mkdir_locking`: `LOCK_OWNER_FILE_PREFIX` (`"owner-"`), `LOCK_FORMAT_VERSION`
  (`"mkdir_lock/v1.0"`), `DEFAULT_LOCK_TIMEOUT_S`, and `DEFAULT_LOCK_POLL_INTERVAL_S`.

### Choosing a Lock (and Why Not `flock` on Shared Mounts)

Match the concurrency mechanism to the workload and mount topology:

1. **Atomic file replacement without a lock:** Use `strif.atomic_output_file()` or
   `strif.atomic_write_text()` when each key has one owner, writes are idempotent, or
   last-writer-wins is valid.
2. **Host-local kernel advisory locks (`flock` / `F_OFD_SETLK` / `LockFileEx`):** Fast
   (~0.03 ms per uncontended cycle) with automatic kernel release on `SIGKILL` or
   container restart for **known host-local paths** (such as `/run` or private
   single-host daemon state) when locking a dedicated writable regular file—never a
   directory fd, never `fcntl(F_SETLK)` in multi-threaded processes, never network or
   FUSE mounts, and never paths swept by `/tmp` cleaners.
3. **`strif.mkdir_lock`:** The right default whenever the path may sit on a **shared,
   user-chosen, or cross-platform mount** (NFSv3/v4, SMB, AWS EFS, GCP Filestore,
   cross-container volumes, workspaces, repositories, or `$HOME`), or when you want one
   zero-dependency, fail-closed, crash-inspectable multi-file mutex across Linux, macOS,
   and Windows without kernel `lockd` wedges.
4. **Transactional database, single-writer daemon, or object-store CAS:** Use a
   single-writer daemon or local SQLite WAL for hot single-host contention; use a server
   database with monotonic fencing tokens for high-frequency multi-host writes; use
   native conditional writes (`If-None-Match` on S3, `ifGenerationMatch` on GCS) for
   object storage and object-store FUSE mounts (`gcsfuse`, `s3fs`, `rclone mount`).

On shared and user-chosen mounts, OS advisory locks
(`flock`/`fcntl`/`lockf`/`LockFileEx`) do not merely lack support—they can **degrade
silently, wedge, hang indefinitely, or drop locks mid-flight**:

- `flock(2)` silently degrades to host-local on Linux NFS directory fds, `nolock`
  mounts, and object-store FUSE (`gcsfuse`).
- NFSv3 NLM (`lockd`/`statd`) can leave dead-client locks wedged until manual admin
  intervention, or hang indefinitely on blocked RPC ports.
- POSIX `fcntl(F_SETLK)`/`lockf(3)` is process-scoped, so closing *any* fd to the same
  inode in another thread drops all of the process’s locks; and `/tmp` cleaners can
  unlink lock files while waiters queue.

Like Git’s `O_CREAT | O_EXCL` `.lock` files, `mkdir_lock` deliberately rejects kernel
advisory locks in favor of visible, crash-inspectable filesystem paths without kernel
`lockd` state or age-based breaking.
It generalizes that approach to multi-file critical sections, with a token-named
`owner-<token>.json` file naming the holder and fail-closed recovery from dead owners
(`reclaim_dead=False` matches Git’s operator-only mode).
For primary-source kernel evidence, the first-principles protocol derivation, and the
full specification, see the
[lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md).

### Semantics and Limits

- **Same user:** Every process sharing a lock must run as the same user, or share a
  group with umask `002` on a setgid, non-sticky parent directory (or an equivalent
  POSIX/NFSv4 ACL). Sticky directories (`/tmp`, `/run/lock`, `/dev/shm`) are unsuitable
  for cross-user locks.
  A permission failure raises `PermissionError` naming this rule.
  A contender that finds another user’s lock it could not wait for without blocking that
  holder’s release raises at once, so a contender never waits in the holder’s way.
  One case remains: if another user’s contender is killed between creating its own
  `.<name>.locktmp/` and removing it, the holder’s release raises `PermissionError`
  until that directory is removed.

- **Recovery is local:** Only a holder proven dead on this machine (matching host name
  and machine ID) and in the same PID namespace is reclaimed automatically (in this
  boot, or on macOS and Linux’s initial PID namespace in an earlier boot).
  The machine ID is a keyed hash of `/etc/machine-id`, the macOS hardware UUID, or the
  Windows `MachineGuid`; the raw ID is never written.
  Because container PID-namespace numbers can repeat across boots, a container or WSL2
  distribution never reclaims a lock across a reboot or container restart—those locks
  stay held until an operator releases them by token.
  Reclaiming assumes machine IDs are unique among machines sharing the directory:
  regenerate `/etc/machine-id` or run `sysprep` on cloned images, or pass
  `reclaim_dead=False` for snapshot-cloned VMs.

- **Durability (`fsync=False` default):** Matching `strif.atomic_write_text()`, `fsync`
  defaults to `False` so normal acquisitions and `timeout=0` try-locks avoid disk
  flushes. Pass `fsync=True` to flush `owner-<token>.json` (and `stage-<token>/` on
  POSIX) to storage before committing when post-power-loss reboot recovery on
  delayed-allocation filesystems is required.
  On macOS, `fsync()` does not flush the drive’s volatile write cache (only
  `fcntl(F_FULLFSYNC)` does, which `strif` does not call), so a power loss there can
  still leave an empty record for operator cleanup.

- **Operator recovery:** `LockTimeoutError` (`holder_token`) and `ls <lock_path>/`
  (which displays `owner-<token>.json` directly) identify the holder.
  Once you have confirmed out of band that the holder’s `host` and `pid` are no longer
  running, call `release_mkdir_lock(lock_path, token="<checked token>")`. Always pass
  the token of the holder you checked—never re-read the directory at release time, which
  could name a live successor.
  Never `rm -r` `<lock_path>`: deleting `owner-<token>.json` in place exposes an empty
  directory or deletes a successor’s lock.

- **Owned by the acquiring process:** The lock is not reentrant: a nested acquire waits
  like any other contender.
  After `fork()`, the child neither holds nor releases the parent’s lock (even across a
  PID-1 collision in a nested Linux PID namespace): leaving a `with mkdir_lock()` block
  in the child does nothing, and `MkdirLock.release()` there raises `RuntimeError`. If
  the parent exits while a child is still working, the lock becomes reclaimable.

- **Timeouts:** `timeout` must be finite and non-negative (`timeout=0` makes one
  attempt). It bounds the **contention retry loop**, never a single blocked kernel or
  unresponsive NFS/SMB syscall (such as a hard-mounted NFS server outage).
  Waiters sleep `poll_interval` with ±50% jitter between attempts.
  A timeout never expires a held lock, so size it to the longest legitimate critical
  section times peak waiters (waiters are not queued).
  Branch on `LockTimeoutError.holder_state` (`LockHolderState`): retry with backoff for
  `"running"` or `"contended"`; retry within your busy budget and then escalate for
  `"unknown"`; see the
  [lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md#performance-durability-and-timeouts)
  for `"dead"` and `"invalid"`.

- **Cost:** On a local external macOS filesystem with `fsync=False`, an uncontended
  acquire-and-release cycle takes about 2.5 ms at the median (versus ~0.03 ms for local
  `flock(2)`). Enabling `fsync=True` adds file and directory flush latency (one to tens
  of milliseconds depending on media and cache policy).
  On network mounts, metadata calls are server round trips, so prefer coarse critical
  sections and `poll_interval` of 0.25–1.0 s.

- **Verification boundary:** The test suite runs multi-process stress, namespace, and
  fault-injection tests on Linux, macOS, and Windows local filesystems.
  Live multi-client NFS and SMB mount validation remains outstanding.

> [!NOTE]
>
> `mkdir_lock()` exclusively owns `lock_path`, `<lock_path>/owner-<token>.json`, and its
> ephemeral administration directory `.<name>.locktmp/`. An empty directory at `lock_path`
> is an unlocked or in-transition state: never share `lock_path` with bare-`mkdir`
> callers, delete `owner-<token>.json` by hand, or place other files inside `lock_path` or
> `.<name>.locktmp/`. Not suitable for object-store FUSE mounts (`gcsfuse`, `s3fs`,
> `rclone mount`), which lack atomic directory rename.

Recommended naming and `.gitignore` rules (name locks `*.lock`, such as
`state/index.lock`; their ephemeral administration directories match `.*.locktmp/`):

```gitignore
# strif mkdir_lock lock directories and ephemeral admin directories
*.lock/
.*.locktmp/
```

Examples:

```python
import json
from pathlib import Path

from strif import acquire_mkdir_lock, atomic_write_text, mkdir_lock

# Portable cross-process lock paired with atomic writes:
index_path = Path("state/index.json")
with mkdir_lock("state/index.lock", timeout=15.0, make_parents=True):
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {"count": 0}
    data["count"] += 1
    atomic_write_text(index_path, json.dumps(data))

# Split acquire/release with a bound MkdirLock handle (Git-style operator-only mode).
# Read the record again under this lease: another writer may have changed it since the
# block above released its lock.
lock = acquire_mkdir_lock("state/index.lock", timeout=15.0, reclaim_dead=False)
try:
    data = json.loads(index_path.read_text(encoding="utf-8"))
    data["count"] += 1
    atomic_write_text(index_path, json.dumps(data))
finally:
    lock.release()
```

## Atomic Vars

`AtomicVar` is a simple zero-dependency thread-safe variable that works for any type.
It simply combines a value with a reentrant lock (`threading.RLock`) to make thread-safe
use of the variable less error prone.

Often the standard “Pythonic” approach is to use locks directly, but for some common use
cases, `AtomicVar` may be simpler and more readable.
Works on any type, including lists and dicts.

Other options include `threading.Event` (for shared booleans), `queue.Queue` (for
producer-consumer queues), and `multiprocessing.Value` (for process-safe primitives).

Examples:

```python
from strif import AtomicVar

# Immutable types are always safe:
count = AtomicVar(0)
count.update(lambda x: x + 5)  # In any thread.
count.set(0)  # In any thread.
current_count = count.value  # In any thread.

# Useful for flags:
global_flag = AtomicVar(False)
global_flag.set(True)  # In any thread.
if global_flag:  # In any thread.
    print("Flag is set")

# For mutable types, consider using `copy` or `deepcopy` to access the value:
my_list = AtomicVar([1, 2, 3])
my_list_copy = my_list.copy()  # In any thread.
my_list_deepcopy = my_list.deepcopy()  # In any thread.

# For mutable types, the `updates()` context manager gives a simple way to
# lock on updates:
with my_list.updates() as value:
    value.append(5)

# Or if you prefer, via a function:
my_list.update(lambda x: x.append(4))  # In any thread.


def load_items() -> list[str]:
    return ["a", "b"]


# You can also use the var's lock directly. In particular, this encapsulates
# locked one-time initialization:
lazy_var: AtomicVar[list[str] | None] = AtomicVar(None)
with lazy_var.lock:
    if lazy_var.value is None:
        lazy_var.set(load_items())
```

## Simple String Template

`StringTemplate` validates a template string at construction time so it allows only
explicitly listed plain field names (rejecting positional fields and attribute/index
traversal such as `{obj.__class__}`), with optional per-field runtime type checking and
`strict=True` rejection of unexpected keyword arguments in `format()`.

```python
>>> from strif import StringTemplate
>>> t = StringTemplate("{name} is {age} years old", ["name", "age"])
>>> t.format(name="Alice", age=30)
'Alice is 30 years old'

>>> t = StringTemplate("{count:3d}@{price:.2f}", [("count", int), ("price", float)])
>>> t.format(count=10, price=19.99)
' 10@19.99'
```

## Multiple String Replacements

`Insertion` and `Replacement` are `NamedTuple`s, so you can pass named instances
(`Insertion(offset, text)`, `Replacement(start, end, text)`) or plain tuples.

- **`insert_multiple(text: str, insertions: Iterable[Insertion | tuple[int, str]]) -> str`**

  Simultaneously inserts multiple strings into `text` at the given offsets (supporting
  negative offsets and clamping out-of-bounds offsets).

- **`replace_multiple(text: str, replacements: Iterable[Replacement | tuple[int, int, str]]) -> str`**

  Simultaneously replaces multiple non-overlapping substrings `(start, end, new_text)`
  in `text`. Raises `ValueError` on negative, reversed, or overlapping ranges.

## Upgrading from v3.1.0

`v3.2.0` drops end-of-life Python 3.10 (`strif==3.1.0` is the final release supporting
3.10), fixes `clean_alphanum_hash()` / `file_mtime_hash()` length truncation (which
changes truncated cache keys), rejects binary inputs in `is_truthy(..., strict=True)`,
and tightens `StringTemplate`, `AtomicVar`, and file-operation validation.

See the full migration details and pre-`3.2.0` cache-key compatibility helper in the
[v3.2.0 release notes](https://github.com/jlevy/strif/releases/tag/v3.2.0) (and
[GitHub Releases](https://github.com/jlevy/strif/releases)).

## FAQ

### Why bother, if it’s so small?

Because it saves time, saves you stupid bugs and clumsy repetition, and has zero (yes
zero) dependencies.

### Are there other libraries that offer these utilities?

A few yes.
Some support has improved in Python 3; for example `textwrap.shorten()` can be
used instead of `abbrev_str()` (that said, strif also offers `abbrev_list()`).

[boltons](https://github.com/mahmoud/boltons) is a much larger library of general
utilities. strif is intended to be much smaller.
The [atomicwrites](https://github.com/untitaker/python-atomicwrites) library is similar
to `atomic_output_file()` but is no longer maintained.
For some others like the base36 tools I haven’t seen equivalents elsewhere.

For file locking, [filelock](https://github.com/tox-dev/filelock) and
[portalocker](https://github.com/wolph/portalocker) wrap OS advisory locks
(`flock`/`fcntl`/`LockFileEx`), which can silently degrade to host-local locks on NFS
and FUSE mounts.
filelock also ships `SoftFileLock`, which, like `mkdir_lock()`, takes no
OS lock: it creates the lock file exclusively and treats its existence as the lock.
As of filelock 4.7.0 (December 2026), its record names the holder’s PID, host name (with
a PID-namespace suffix outside the initial namespace), and start time (on Linux,
combined with the boot ID), and it breaks a lock whose holder is gone from a host of the
same name. Two differences remain.
filelock identifies a machine by host name alone, so a second machine with the same name
counts as this one, where `mkdir_lock()` also requires a matching machine ID. And
filelock breaks locks by age (any lock older than an optional `lifetime`, and a
malformed record left unchanged for 2 seconds), where `mkdir_lock()` never does.
`mkdir_lock()` also retires `<lock>/owner-<token>.json` atomically to a unique
per-attempt receipt, eliminating ABA displacement by construction; see the
[lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md)
for the design.

If you don’t want the dependency on strif, also feel free to just copy the bit you want!
They’re short.

### Is it mature?

I’ve used many of these functions in production situations for years.
All 49 public exports are covered by a cross-platform test suite (Linux Python
3.11–3.15, macOS, and Windows) including failure-injection and concurrency tests, with
the hardened `move_file()` and backup-rotation paths updated in `v3.2.0`. And they’re
still small enough you can inspect them yourself.

`mkdir_lock()` is new in `v4.0.0` (first published as `v4.0.0rc1`). Its test suite runs
multi-process stress, namespace, and fault-injection tests on Linux, macOS, and Windows
local filesystems; live multi-client NFS and SMB mount validation remains outstanding.

* * *

## Development

For cross-platform file locking research and protocol details, see the
[lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md).

For how to install uv and Python, see [installation.md](docs/installation.md).

For development workflows, see [development.md](docs/development.md).

For instructions on publishing to PyPI, see [publishing.md](docs/publishing.md).

* * *

*This project was built from
[simple-modern-uv](https://github.com/jlevy/simple-modern-uv).*

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
