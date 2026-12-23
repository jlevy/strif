# strif

Strif is a focused, zero-dependency library of 49 string, file, and concurrency
utilities for modern Python (3.11+)—core string, hashing, and atomic-file helpers (~2.7k
LOC) alongside a hardened cross-platform `mkdir_lock` module (~4.4k LOC).

It provides a minimal set of primitives for filesystem and concurrency work that is easy
to get subtly wrong—atomic file writes, safe temp files, portable file locking, sortable
IDs, and stable hashing—saving the extensive development, debugging, and testing cycles
that otherwise recur across projects as non-atomicity, locking, and edge-case bugs keep
cropping up.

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

Strif is designed so any coding agent that reads it can either install it directly or
learn and copy from it to level up its Python code—avoiding pitfalls and common
confusions (non-atomic writes, broken network-mount locking, temp-file leaks, unstable
hashes) that otherwise take expensive testing or production incidents to surface.
Its surface area is focused and self-contained enough that once you point an agent to
it, it breaks the recurring cycle of re-implementing, debugging, and re-testing the same
subtle helpers across projects.
A prompt as simple as this is usually enough:

> Run `uv add strif` and review its docs, then always use it for atomic file writes,
> file locking, timestamps and IDs, and similar best practices from now on.

The whole library (all zero-dependency):

- **Atomic file operations** with parent-dir creation and optional backups, so an
  interrupted or crashed run never leaves a partial or corrupt file in its final
  location. See `atomic_output_file()`, `atomic_write_text()`, `atomic_write_bytes()`,
  `copyfile_atomic()`, `copytree_atomic()`, `move_file()`, `move_to_backup()`,
  `copy_to_backup()`, `make_parent_dirs()`, `rmtree_or_file()`, `chmod_native()`.

- **Temporary files and directories** with automatic cleanup and safe file-descriptor
  handling. See `temp_output_file()`, `temp_output_dir()`.

- **Cross-platform file locking (`mkdir_lock`)**: a `flock`-free advisory directory
  mutex for everyday cross-process locking on Linux, macOS, and Windows—local disks,
  VM/container volumes, and standard network mounts—without kernel `lockd` wedges or
  thread-scoped `fcntl` traps.
  New in `v4.0.0`, backed by automated local and live NFS/SMB CI suites (see
  [Supported and Tested Filesystems](#supported-and-tested-filesystems)). See
  `mkdir_lock()`, `acquire_mkdir_lock()`, `release_mkdir_lock()`, `MkdirLock`,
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

That’s all!
The core helpers (~2.7k LOC across 5 files) are short and self-contained, and
`mkdir_locking.py` (~4.4k LOC, single stdlib-only file) is documented in full in its
docstrings and the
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

Simple, portable file locking has been a notoriously messy systems problem for decades,
and decades of buggy lock recipes make it especially confusing for coding agents.
Before getting into protocol details, four basic facts govern most real-world file
locking:

1. **Network drives are normal infrastructure:** NFS, SMB, and cloud/enterprise shared
   volumes are stable, standard infrastructure, and code written for a “local” path
   rarely stays on a local disk forever as deployments change.
2. **OS advisory locks (`flock` / `fcntl` / `LockFileEx`) generally do not work reliably
   on network drives:** They silently degrade to host-local locks, wedge on crashed
   clients, or fail across mounts.
3. **FUSE mounts over object stores or remote transports (`gcsfuse`, `s3fs`,
   `rclone mount`, `sshfs`) are not built for concurrent POSIX I/O or file locking:**
   They funnel POSIX metadata calls through a userspace daemon over non-POSIX HTTP or
   SFTP transports, where missing atomic directory semantics, stale caches, and
   transport stalls cause hangs and races under real concurrent workloads even without
   locks. They are fine for light single-client access, not for production concurrency or
   lock paths (use native conditional writes on object storage, or a local/NFS/SMB
   volume or database).
4. **`mkdir_lock` uses standard atomic directory operations instead:** Based on the
   primary-source research and `mkdir_lock/v1.0` specification in the
   [lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md),
   it gives CLIs, developer tools, and coding-agent apps one zero-dependency drop-in
   mutex that works safely across local disks, VM/container volumes, SMB, FAT/exFAT, and
   default-option NFSv3/v4—with zero unlocked clutter, automatic recovery from
   proven-dead local holders, and **fail-closed** safety across hosts (blocking until
   released by token rather than guessing a remote holder is dead).

- **`mkdir_lock(lock_path, *, timeout=30.0, poll_interval=0.05, reclaim_dead=True,
  make_parents=False, fsync=True)`**: Context manager yielding a `MkdirLock`
  (`lock_path`, `token`, `released`, `release()`). Stages `owner-<token>.json` in an
  ephemeral `.<name>.locktmp/`, flushes it by default (`fsync=True`), publishes it to
  `lock_path` in one atomic `os.rename()`, and removes `.<name>.locktmp/` whenever
  empty. With `reclaim_dead=True` (default), proven-dead local holders (same host,
  machine ID, and PID namespace, plus verified local-filesystem earlier boots on
  Linux/macOS) are reclaimed; live, remote, and ambiguous holders never expire by age.
  Pass `reclaim_dead=False` for Git-style operator-only mode.
  Normal exit raises `LockLostError` if the lock was lost externally and propagates
  release `OSError`; if the `with`-block body raised, release errors are logged and
  attached via `Exception.add_note()` naming `release_mkdir_lock(...)`.
- **`acquire_mkdir_lock(...) -> MkdirLock`** and **`release_mkdir_lock(lock_path, *,
  token)`**: Split acquire/release handle and operator recovery path.
  Acquisition raises `LockTimeoutError` (`.lock_path`, `.holder_token`,
  `.holder_state: LockHolderState`) on timeout, or `NotADirectoryError` if `lock_path`
  is a symlink, Windows junction/reparse point, or regular file.
  Top-level `strif` exports these seven runtime symbols; protocol constants
  (`LOCK_FORMAT_VERSION`, `LOCK_OWNER_FILE_PREFIX`, default timeouts) live on
  `strif.mkdir_locking`.

### Choosing a Lock

| Feature | `strif.mkdir_lock` | `filelock.FileLock` | `filelock.SoftFileLock` | `filelock.StrictSoftFileLock` | SQLite WAL |
| --- | --- | --- | --- | --- | --- |
| Safe on local Linux, macOS, Windows | ✅ | ✅ | ✅ | ✅ | ✅ |
| Safe on default-option NFS (v3/v4) | ✅ | ❌ | ❌ | ⚠️ (`noac` only) | ❌ |
| Safe on SMB and FAT/exFAT | ✅ | ❌ | ⚠️ (no break) | ❌ (needs link) | ❌ |
| Never evicts a paused (`SIGSTOP`/sleep) holder | ✅ | ✅ (local) | ✅ (no TTL) | ✅ | ✅ |
| Auto-recovers after local `SIGKILL` / crash | ✅ | ✅ (kernel) | ⚠️ (local only) | ❌ (manual) | ✅ |
| ABA-safe reclaim and zero unlocked clutter | ✅ | ❌ (stays) | ⚠️ (local only) | ⚠️ (`.filelock/`) | ❌ (DB files) |
| Hot local throughput (~10k+ ops/sec) | ❌ (~1–3 ms) | ✅ (~0.03 ms) | ⚠️ (~0.5–2 ms) | ❌ (30+ syscalls) | ✅ |
| Source size (LOC) | ~4.4k (`mkdir_locking.py`; core `strif` ~2.7k) | ~16.1k (69-file pkg) | ~16.1k (69-file pkg) | ~16.1k (69-file pkg) | Stdlib C engine |
| Runtime dependencies | 0 | 0 | 0 | 0 | 0 (stdlib) |
| Maturity | New (Dec 2026; `strif` 11+ yrs) | ~13 yrs (since 2014) | ~11 yrs base; v4 reclaim ~2 mos | ~5 mos (since Jul 2026) | 16+ yrs (WAL since 2010) |
| Project link | [jlevy/strif](https://github.com/jlevy/strif) | [tox-dev/filelock](https://github.com/tox-dev/filelock) | [tox-dev/filelock](https://github.com/tox-dev/filelock) | [tox-dev/filelock](https://github.com/tox-dev/filelock) | [sqlite.org/wal](https://www.sqlite.org/wal.html) |

*(**ABA-safe** refers to the standard concurrency **ABA problem**, where a lock path
moves from occupied [**A**] to removed [**B**] to re-acquired by a new holder
[**A** again] while a delayed releaser or reclaimer is paused, tricking it into deleting
the successor’s live lock; `noac` disables NFS attribute caching; **TTL** is
time-to-live expiry.)*

- **No lock needed:** Use `strif.atomic_output_file()` or `strif.atomic_write_text()`
  for single-owner or idempotent single-file updates.
- **Hot local state:** Use **SQLite (WAL, write-ahead log mode)**, another transactional
  database, or a single-writer daemon first; for dedicated host-local regular files,
  [filelock](https://github.com/tox-dev/filelock)’s `FileLock` wraps kernel advisory
  locks cleanly.
- **Everyday cross-process CLI and agent-app locking:** Use `strif.mkdir_lock` whenever
  user-chosen paths may span local disks, VM/container volumes, SMB, FAT/exFAT, or
  NFSv3/v4, or when you want a zero-dependency, crash-inspectable multi-file mutex.
  (Avoid ad-hoc FUSE mounts over object stores or remote transports—`gcsfuse`, `s3fs`,
  `rclone mount`, and `sshfs` are unsupported; see the
  [lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md#operational-boundaries)
  for why.)

For kernel evidence, the full 8-alternative comparison (including `flufl.lock`,
`proper-lockfile`, Git `.lock`, Mercurial, and `SoftFileLease`), and the
`mkdir_lock/v1.0` specification, see the
[lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md).

### Supported and Tested Filesystems

`mkdir_lock()` is new in `v4.0.0` and relies only on standard atomic directory
operations (`mkdir`, `rename`, `rmdir`), so it works across local and standard network
filesystems without OS lock daemons:

- **Tested in automated CI (`ci.yml`, `verify-network-fs.yml`):** Local Linux (`ext4`,
  Python 3.11–3.15, real PID namespaces), macOS (`APFS`), and Windows (`NTFS`), plus
  live two-client-cache loopback Linux **NFSv4.2**, **NFSv3**, and **SMB 3.0** (both
  default `serverino` and synthetic-inode `noserverino`, using default caching—not
  `noac`).
- **Tested in manual Linux and multi-host VM runs:** `tmpfs`, `overlayfs` (Docker/K8s
  container rootfs), `btrfs`, `xfs`, and `bindfs` (FUSE passthrough), plus 3-VM QEMU
  multi-host **NFSv4.2** (kernels 6.8 and 7.0) and **NFSv3**.
- **Expected to work, not yet live-tested in CI:** **NFSv4.1** (AWS EFS, Azure Files,
  GCP Filestore), **FAT/exFAT**, VM host shares (`9p`, `virtiofs`), `ZFS`, non-Linux SMB
  clients (macOS/Windows), and remote cloud-managed filers.
- **Unsupported:** Ad-hoc FUSE mounts over object stores or remote transports
  (`gcsfuse`, `s3fs`, `rclone mount`, `sshfs`).

See the test suites
([`tests/test_mkdir_locking.py`](https://github.com/jlevy/strif/blob/master/tests/test_mkdir_locking.py),
[`devtools/verify_network_fs.py`](https://github.com/jlevy/strif/blob/master/devtools/verify_network_fs.py))
and the
[verification boundary](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md#verification-boundary)
for exact test coverage.

### Key Semantics and Limits

- **Durability (`fsync=True` default):** Flushes `owner-<token>.json` and its stage
  directory before commit so a power cut on delayed-allocation filesystems like ext4
  (which can record a rename before flushing file bytes) leaves a complete,
  reboot-recoverable record instead of a zero-length wedge (typically ~1–2 ms on local
  SSDs; pass `fsync=False` to opt out in fast try-lock loops).
- **Fail-closed local recovery and operator release:** Only proven-dead local holders
  are reclaimed automatically.
  Crashed holders on another host (or across container restarts) stay fail-closed until
  you confirm the holder is gone and run
  `release_mkdir_lock(lock_path, token="<holder_token>")`—never `rm -r` `<lock_path>`.
  Cold-booted Linux and macOS VM/container clones (distinct kernel `boot_id` UUIDs) fail
  closed on shared mounts including NFS, SMB, `9p`, and FUSE; however, **Windows VMs**
  (which lack a kernel boot UUID—run `sysprep` so each clone has a unique `MachineGuid`)
  and **live RAM-snapshot-cloned microVMs or checkpoint/restore (`CRIU`) restores**
  running concurrently against a shared mount under an identical `boot_id` require
  unique machine IDs (or hostnames) or `reclaim_dead=False`. Hostname and machine ID are
  read live on each acquire/reclaim probe so processes already running before a snapshot
  pick up rotated identities immediately.
- **Process and user boundaries:** Not **reentrant** (one process or thread cannot
  acquire the same lock twice concurrently); forked children never hold or release a
  parent’s lock. Processes sharing a lock must run as the same user, or share a group
  with umask `002` on a setgid, non-sticky parent directory (sticky directories like
  `/tmp` block peers from removing each other’s entries) or an equivalent ACL.
- **Timeouts:** `timeout` bounds the contention loop (with jittered `poll_interval`),
  not a blocked kernel or network syscall; branch on `LockTimeoutError.holder_state`.
- **Exclusive ownership:** `mkdir_lock()` exclusively owns `lock_path` and
  `.<name>.locktmp/`; never create or delete files inside them by hand.

Recommended `.gitignore` rules (for locks named `*.lock`):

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

### Why use strif instead of writing helpers inline?

Because it has zero dependencies and saves the repeated cycles of development,
debugging, and testing that recur across projects—especially with coding agents—as
non-atomicity, locking, temp-file, and hashing bugs keep cropping up.

### Are there other libraries that offer these utilities?

A few yes.
Some support has improved in Python 3; for example `textwrap.shorten()` can be
used instead of `abbrev_str()` (that said, strif also offers `abbrev_list()`).

[boltons](https://github.com/mahmoud/boltons) is a much larger, broad-scope library of
general utilities. strif stays focused on a minimal set of high-leverage string, file,
and concurrency primitives.
The [atomicwrites](https://github.com/untitaker/python-atomicwrites) library is similar
to `atomic_output_file()` but is no longer maintained.
For some others like the base36 tools I haven’t seen equivalents elsewhere.

For file locking, [filelock](https://github.com/tox-dev/filelock) and
[portalocker](https://github.com/wolph/portalocker) wrap OS advisory locks
(`flock`/`fcntl`/`LockFileEx`), which suit dedicated host-local regular files but can
degrade or wedge on network and virtualized mounts.
filelock 4.7.0 also ships `SoftFileLock`, which avoids OS locks and records PID, host
name, and a start token to recover dead same-host holders on local Linux and macOS.
Three differences separate `mkdir_lock()` from `SoftFileLock`: (1) ABA-safe reclaim on
shared mounts via token-named retirement (`owner-<token>.json` moved to a unique
per-attempt receipt), (2) a complete owner record at birth published in one atomic
directory rename with no empty-file window, and (3) tighter machine-identity scoping
(keyed machine-ID hash [HMAC] plus local-filesystem and earlier-boot timestamp guards,
with no age-based breaking)—all in one auditable ~4.4k-line stdlib-only module (with
core `strif` at ~2.7k LOC across 5 files) versus `filelock` 4.7.0’s ~16.1k LOC across 69
files. See the
[lock reference](https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md)
for the full comparison and protocol design.

If you don’t want the dependency on strif for the core helpers, also feel free to just
copy the bit you want!
They’re short and self-contained.

### Is it mature?

I’ve used many of these functions in production situations for years.
All 49 public exports are covered by a cross-platform test suite (Linux Python
3.11–3.15, macOS, and Windows) including failure-injection and concurrency tests, with
the hardened `move_file()` and backup-rotation paths updated in `v3.2.0`. And they’re
still small enough you can inspect them yourself.

`mkdir_lock()` is new in `v4.0.0` (first published as `v4.0.0rc1`) and is covered by
multi-process stress, real Linux namespace, fault-injection, and live loopback NFS/SMB
CI suites; see [Supported and Tested Filesystems](#supported-and-tested-filesystems) for
the exact filesystem coverage and boundaries.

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
