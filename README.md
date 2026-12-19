# strif

Strif is a compact (\~5,000 lines across 6 modules) library of \~50 string, file, and
concurrency utilities for modern Python (3.11+). It has **zero dependencies**.

It is simply a few functions and tricks that have repeatedly shown value in various
projects. The goal is not to give a comprehensive suite of utilities but simply to
complement the standard libraries and fill in a few gaps.

> [!TIP]
>
> If you are using `strif`, you might also want to check out
> [prettyfmt](https://github.com/jlevy/prettyfmt), another small library built on `strif`
> for human-readable formatting of objects, sizes, durations, and dates.

> [!TIP]
>
> Given the rise of supply-chain attacks on Python packages, `strif` has **ZERO runtime
> dependencies**. You can read or have an agent audit the entire codebase in minutes.

## Why Use strif (Especially with Coding Agents)

Strif is a simple way to get better Python out of coding agents. It is small enough that
once you tell an agent to use it, it adopts it consistently—enforcing good habits like
atomic file writes, sortable timestamped IDs, and stable hashing instead of reinventing
them incorrectly each time:

> Run `uv add strif` and review its docs, then always use it for atomic file writes,
> timestamps and IDs, and similar best practices from now on.

The whole library (all zero-dependency):

- **Atomic file operations** with parent-dir creation and optional backups, so an
  interrupted or crashed run never leaves a partial or corrupt file in its final location.
  See `atomic_output_file()`, `atomic_write_text()`, `atomic_write_bytes()`,
  `copyfile_atomic()`, `copytree_atomic()`, `move_file()`, `move_to_backup()`,
  `copy_to_backup()`, `make_parent_dirs()`, `rmtree_or_file()`, `chmod_native()`.

- **Temporary files and directories** with automatic cleanup and safe file-descriptor
  handling. See `temp_output_file()`, `temp_output_dir()`.

- **Cross-platform file locking (`mkdir_lock`)**: a `flock`-free advisory directory mutex
  that works consistently across Linux, macOS, Windows, NFSv3/v4, and SMB without kernel
  `lockd` wedges or thread-scoped `fcntl` traps. See `mkdir_lock()`,
  `acquire_mkdir_lock()`, `release_mkdir_lock()`, `MkdirLock`, `LockTimeoutError`.

- **Random and timestamped IDs** in **base 36** (concise, case-insensitive,
  filename-safe), including UTC ISO-timestamped IDs that sort by creation time.
  See `new_uid()`, `new_timestamped_uid()`, `iso_timestamp()`, `format_iso_timestamp()`,
  `base36_encode()`, `clean_alphanum()`, `clean_alphanum_hash()`.

- **File and string hashing** with hex, base64, base36, and prefixed outputs—good for
  cache keys and deduplication. See `Hash`, `hash_string()`, `hash_file()`,
  `file_mtime_hash()`.

- **An `AtomicVar` type**: a thread-safe variable (an `RLock` around any value) that
  makes correct concurrent access the easy path.

- **String utilities** for replacing or inserting multiple substrings at once, validated
  string templates, and idempotent `str`/`bytes` normalization.
  See `StringTemplate`, `replace_multiple()`, `insert_multiple()`, `ensure_str()`,
  `ensure_bytes()`, `lenb()`.

- **Abbreviate, quote, and parse values** for clean logging, display, and CLI flags.
  See `abbrev_str()`, `abbrev_list()`, `single_line()`, `is_quotable()`,
  `quote_if_needed()`, `is_truthy()`.

All functions are small and self-contained, so see the docstrings or source for full
details.

## Installation

```sh
# Use uv (recommended)
uv add strif
# Or pip
pip install strif
```

## Text Abbreviations, Formatting, and Parsing

- **`abbrev_str(string: str, max_len: int | None = 80, indicator: str = '…') -> str`**

  Abbreviates a string and appends an indicator if the content exceeds `max_len`.

- **`abbrev_list(items: Sequence[Any], max_items: int = 10, item_max_len: int | None = 40, joiner: str = ', ', indicator: str = '…') -> str`**

  Shortens each element of a sequence and appends `indicator` if the sequence is truncated.

- **`single_line(text: str) -> str`**

  Converts multi-line text into a single line by collapsing whitespace to single spaces.

- **`is_quotable(s: str) -> bool`** and **`quote_if_needed(arg: Any, ...) -> str`**

  Checks whether a string needs quoting and formats strings or `Path` objects for display,
  adding quotes only when needed for clarity (for example, filenames with spaces).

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
> readable, concise identifier, API key format, or hash format, consider base 36:
>
> - Base 36 is briefer than hex and avoids non-alphanumeric characters.
> - Base 36 is case insensitive, making it safe for filenames on case-insensitive
>   filesystems (such as macOS and Windows).
> - Base 36 is easier to read aloud or type manually than base 64.
> - Base 36 is only `log(64)/log(36) - 1 ≈ 16%` longer than base 64.

- **`new_uid(bits: int = 64) -> str`**

  Generates a random base36 alphanumeric string with at least `bits` of entropy using
  `random.SystemRandom()`.

- **`new_timestamped_uid(bits: int = 32) -> str`**

  Creates a sortable unique ID starting with a fixed-width UTC timestamp, 6-digit
  microseconds, and random base36 suffix. *Example*: `20150912T084555Z-378465-43vtwbx`.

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

  Combines a cleaned alphanumeric prefix with a base36 SHA1 digest (up to 31 characters),
  truncating the prefix to stay within `max_length`. If `max_length` is shorter than the
  digest, the full digest is still returned so uniqueness is not silently discarded; pass
  `max_hash_len` to cap the digest length explicitly (trading collision resistance for
  shorter output).

## File Hashing

- **`file_mtime_hash(path: str | Path) -> str`**

  Computes a fast hash from a file’s name, size, and nanosecond modification time
  (`st_mtime_ns`), without reading file contents. Useful for fast cache keys.

- **`hash_string(string: str, algorithm: HashAlgorithm | str = 'sha1') -> Hash`** and
  **`hash_file(file_path: str | Path, algorithm: HashAlgorithm | str = 'sha1') -> Hash`**

  Stream-hashes files or strings and returns a frozen `Hash` object exposing `.value`,
  `.hex`, `.base64`, `.base36`, and `.with_prefix`.

## Atomic File Operations with Optional Backups

> [!TIP]
>
> When creating or replacing a file in one operation, write to a temporary file in the
> destination directory and atomically rename it into place once complete. That way,
> interruptions or failures never leave partial or corrupt output at the final path.

- **`atomic_output_file(dest_path: str | Path, make_parents: bool = False, backup_suffix: str | None = None, tmp_suffix: str = '.partial', force: bool = False)`**

  Context manager for publishing files, symlinks, or directories atomically. Stages output
  in the destination directory and renames the completed payload into place on clean exit.

- **`atomic_write_text(dest_path: str | Path, text: str, make_parents: bool = False, backup_suffix: str | None = None, encoding: str = 'utf-8', mode: int | None = None) -> None`** and **`atomic_write_bytes(dest_path: str | Path, data: bytes, make_parents: bool = False, backup_suffix: str | None = None, mode: int | None = None) -> None`**

  Convenience wrappers around `atomic_output_file()` for whole strings or byte buffers,
  with optional permission enforcement (`mode=0o600`, etc.) applied before publication.

- **`copyfile_atomic(source_path: str | Path, dest_path: str | Path, make_parents: bool = False, backup_suffix: str | None = None, force: bool = False, preserve_mode: bool = False) -> None`**

  Atomically copies a file while preserving nanosecond timestamps. Respects the process
  umask by default (`preserve_mode=False`); pass `preserve_mode=True` to copy source
  permission bits verbatim.

- **`copytree_atomic(source_path: str | Path, dest_path: str | Path, make_parents: bool = False, backup_suffix: str | None = None, symlinks: bool = False, force: bool = False) -> None`**

  Recursively copies a directory, symlink, or regular file, staging the copy before
  publishing it at `dest_path`.

- **`move_to_backup(path: str | Path, backup_suffix: str | None = '{timestamp}.bak') -> Path | None`** and **`copy_to_backup(path: str | Path, backup_suffix: str | None = '{timestamp}.bak', symlinks: bool = False) -> Path | None`**

  Moves or atomically copies an existing file, symlink, or directory to a backup path and
  returns the backup `Path` (or `None` if nothing existed or `backup_suffix` is `None`).
  `copy_to_backup()` preserves mode, timestamps, and (on Linux) extended attributes and
  POSIX ACLs consistently for both files and directories. It follows symlinks by default
  (`symlinks=False`) to capture a standalone snapshot; pass `symlinks=True` to preserve
  symlinks as links.

- **`move_file(src_path: str | Path, dest_path: str | Path, keep_backup: bool = True, backup_suffix: str = '{timestamp}.bak') -> None`**

  Moves a file, symlink, or directory to `dest_path`, creating parent directories and
  validating `src_path` before displacing `dest_path`. Same-device moves rename directly;
  cross-device (`EXDEV`) moves stage a complete copy beside `dest_path` (preserving mode,
  timestamps, and Linux extended attributes and POSIX ACLs, and handling Windows junctions
  safely via standard library copy helpers) before committing and removing `src_path`.
  Honors no-clobber semantics when `keep_backup=False`.

- **`make_parent_dirs(path: str | Path, mode: int = 0o777) -> Path`**,
  **`rmtree_or_file(path: str | Path, ignore_errors: bool = False) -> None`**, and
  **`chmod_native(path: str | Path, mode_expression: str, recursive: bool = False) -> None`**

  Helpers for creating parent directories, removing files, symlinks, and directory trees
  uniformly, and invoking POSIX `chmod` safely (with `--` option termination).

### Concurrency, Atomicity, and Metadata Contract

**Guaranteed:**

- **Atomic publication (no partial files):** All atomic write, copy, and move helpers
  stage output beside `dest_path` before publishing, so a partial or half-written payload
  never appears at `dest_path`.
- **Single-writer and concurrent-reader replacement:** Same-device regular-file
  replacement with `backup_suffix=None` (and `force=False` on `atomic_output_file()` and
  `copyfile_atomic()`) replaces `dest_path` with a single `os.replace()`, keeping
  `dest_path` continuously visible to concurrent readers.
- **Safe no-clobber (`keep_backup=False`):** `move_file(..., keep_backup=False)` tries
  native platform no-replace rename first (`renameat2` on Linux, `renameatx_np` on macOS,
  `os.rename` on Windows), then falls back on POSIX to `os.link` (for regular files, when
  available), `os.symlink` (for symlinks), and `os.mkdir` followed by `os.rename` (for
  directories, which introduces a brief empty-directory reservation window). If a target
  already exists, it fails safely rather than overwriting it.
- **Rollback on failed replacement:** Backup preparation completes before `src_path` is
  consumed, and failed publication rolls back displaced targets automatically. If a double
  fault prevents rollback, the raised error identifies the surviving recovery paths.

**Limitations and non-goals:**

- **Swap window for backups and directory replacement:** Rotating an existing target to
  `backup_path` (when `backup_suffix` is set) or replacing an existing directory
  (`force=True`) uses a unified rename-first rotation: `dest_path` is briefly absent while
  the prior target is moved aside before the new payload is renamed into place.
- **Cross-device `move_file()` assumes no concurrent writer on `src_path`:** Like `mv(1)`
  and `shutil.move()`, a cross-device move stages a copy beside `dest_path`, publishes it,
  and removes `src_path`; it does not defend against an uncoordinated concurrent writer
  mutating `src_path` during the move.
- **Metadata policy:** `copy_to_backup()` and cross-device `move_file()` preserve mode,
  timestamps, and (on Linux) extended attributes and POSIX ACLs consistently for both
  files and directories. `copyfile_atomic()` preserves nanosecond timestamps and defaults
  to the umask-masked source mode (`preserve_mode=False`), or verbatim source mode when
  `preserve_mode=True`.
- **Hidden recovery names and cleanup warnings:** Failed or hard-killed operations may
  leave sibling recovery entries named `.<name>.<uid>.old` (a displaced target or backup)
  or `<name><uid>.partial` (an incomplete staged payload). If post-commit cleanup of a
  displaced entry fails, the operation stays committed and emits a `RuntimeWarning` naming
  the leftover path.
- **Crash durability:** Atomic rename provides atomic visibility to other processes, not
  `fsync` durability across power loss.

Example usage:

```python
from strif import atomic_output_file

with atomic_output_file("some-dir/my-final-output.txt", make_parents=True) as temp_target:
    with open(temp_target, "w") as f:
        f.write("some contents")
```

Or, for the common whole-value case:

```python
from strif import atomic_write_text

atomic_write_text("some-dir/my-final-output.txt", "some contents", make_parents=True)
```

And in place of `shutil.copyfile`:

```python
from pathlib import Path

from strif import copyfile_atomic

source_path = Path("source.txt")
source_path.write_text("some contents")
dest_path = Path("some-dir/copied-output.txt")
copyfile_atomic(source_path, dest_path, make_parents=True)
```

If an exception occurs during writing, the partial output remains at a sibling temporary
path in the same directory (with a name like `some-dir/my-final-output.txtXXXXX.partial`),
while the final destination remains intact.

With parent creation and timestamped backups:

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

## Temporary Files and Directories

Context managers for auto-deleting temporary files or directories on normal exit:

```python
import os
import tempfile

from strif import temp_output_dir, temp_output_file

with temp_output_file("my-scratch.") as (fd, path):
    # fd is always closed on exit; the file is removed on normal termination.
    os.write(fd, b"data")

with temp_output_dir("work-dir.", dir=tempfile.gettempdir()) as work_dir:
    # Create files inside work_dir; the directory is removed on normal termination.
    (work_dir / "item").write_text("data")
```

By default (`always_clean=False`), temporary files and directories are retained on error
for debugging (while `temp_output_file()` still closes `fd`). Pass `always_clean=True` to
remove them unconditionally. `temp_output_file()` owns `fd` and closes it on exit. On
POSIX, it holds an internal duplicate file descriptor until context exit to verify
open-file-description identity (so closing `fd` early and reopening even the same path
will not close the new handle); because that duplicate stays open until exit, each context
uses two descriptors and closing `fd` inside the block does not release `flock` locks or
unlinked disk space until exit. On Windows, it guards against different-file FD reuse via
`samestat`. Use `path` or `os.dup(fd)` if you need an independently owned descriptor.

## File Locking (`mkdir_lock`)

Cross-platform, NFS- and SMB-safe advisory directory mutex using atomic staged directory
rename:

- **`mkdir_lock(lock_path, *, timeout=30.0, poll_interval=0.05, reclaim_dead=True)`**

  Context manager holding an exclusive directory lock at `lock_path` (auto-creating
  missing parent directories, unlike `atomic_output_file()` which defaults to
  `make_parents=False`). Implements the `strif` Directory Lock Format and Protocol
  Specification (`mkdir_lock/v1.0`): stages `lock_info.json` inside an ephemeral
  `.<name>.locktmp/` directory using UTC-timestamped base36 IDs and publishes it to
  `lock_path` in one atomic `os.rename()` syscall, removing `.<name>.locktmp/` whenever
  empty. With `reclaim_dead=True` (default), holders strictly proven dead on the local
  `(host, boot_id, pidns, pid, start_ticks/create_time)` scope are quarantined atomically
  into non-empty `stale-<token>` tombstones protected by `guard-<id>` hazard pointers;
  live local holders, remote holders, and records with missing or mismatched scope are
  never evicted by age. Pass `reclaim_dead=False` for Git-style operator-only fail-closed
  mode. On normal exit from the `with` block, `OSError` during release propagates so a
  stranded lock is never hidden; if the body itself raised an exception, that exception
  is preserved and the secondary release failure is logged as a warning.

- **`acquire_mkdir_lock(...) -> MkdirLock`** and **`release_mkdir_lock(lock_path, ...)`**

  Split acquire/release API returning a token- and inode-bound `MkdirLock` handle whose
  `.release()` safely releases only its own acquisition—use this API when you need to
  retry a failed unlock without risking releasing a successor. Raises `LockTimeoutError`
  if the lock cannot be acquired within `timeout`, and `NotADirectoryError` immediately if
  `lock_path` is a symlink, NTFS junction/reparse point, or regular file.

### Why `mkdir_lock` (and Why Not `flock`)?

`mkdir_lock` is a `flock`-free alternative to `flock` that is often preferable even for
“local” scripts, which routinely run on NFS home directories, cloud filestores (AWS EFS,
GCP Filestore), SMB shares, or bind mounts. OS advisory locks
(`flock`/`fcntl`/`lockf`/`LockFileEx`) do not merely lack support on some mounts—they can
**degrade silently, wedge, hang indefinitely, or drop locks mid-flight**:

- `flock(2)` silently degrades to host-local on Linux NFS directory fds, `nolock` mounts,
  and object-store FUSE (`gcsfuse`).
- NFSv3 NLM (`lockd`/`statd`) can leave dead-client locks wedged until reboot or manual
  admin intervention, or hang indefinitely on blocked RPC ports.
- POSIX `fcntl(F_SETLK)`/`lockf(3)` is process-scoped, so closing *any* fd to the same
  inode in another thread drops the process’s lock; and `/tmp` cleaners can unlink lock
  files while waiters queue.

Like Git’s `O_CREAT | O_EXCL` `.lock` files, `mkdir_lock` deliberately rejects kernel
advisory locks in favor of visible, crash-inspectable filesystem paths without kernel
`lockd` state or age-based breaking. It generalizes that philosophy to arbitrary
multi-file critical sections via 1-syscall staged directory rename with atomic
`lock_info.json` and fail-closed scoped dead-owner recovery (`reclaim_dead=False` matches
Git’s operator-only mode).

For full primary-source kernel evidence, the Git lockfile comparison, first-principles
protocol rationale, and the `strif` Directory Lock Format and Protocol Specification
(`mkdir_lock/v1.0`), see [docs/mkdir-lock-reference.md](docs/mkdir-lock-reference.md). Use
`mkdir_lock` as the default filesystem mutex on both local and shared POSIX mounts; for
high-frequency single-host coordination prefer a single-writer daemon or SQLite, and for
object storage or high-frequency multi-host writes use a database or object-store
conditional writes.

> [!NOTE]
>
> `mkdir_lock()` exclusively owns `lock_path`, `<lock_path>/lock_info.json`, and its
> ephemeral administration directory `.<name>.locktmp/` (POSIX `rename` overwrites an
> existing empty directory). Never create a bare empty directory at `lock_path`, delete
> `lock_info.json`, or place other files inside `lock_path` or `.<name>.locktmp/`. Not
> suitable for object-store FUSE mounts (`gcsfuse`, `s3fs`), which lack atomic directory
> rename.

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
with mkdir_lock("state/index.lock", timeout=15.0):
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {"count": 0}
    data["count"] += 1
    atomic_write_text(index_path, json.dumps(data), make_parents=True)

# Split acquire/release with a bound MkdirLock handle (Git-style operator-only mode):
lock = acquire_mkdir_lock("state/index.lock", timeout=15.0, reclaim_dead=False)
try:
    atomic_write_text(index_path, json.dumps({"count": 2}), make_parents=True)
finally:
    lock.release()
```

## Atomic Vars

`AtomicVar` is a simple zero-dependency thread-safe variable that works for any type. It
pairs a value with a reentrant lock (`threading.RLock`) to make thread-safe access less
error prone.

Other stdlib options include `threading.Event` (for shared booleans), `queue.Queue` (for
producer-consumer queues), and `multiprocessing.Value` (for process-safe primitives).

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

# For mutable types, the `updates()` context manager locks in-place mutations:
with my_list.updates() as value:
    value.append(5)

# Or via a function:
my_list.update(lambda x: x.append(4))  # In any thread.


def load_items() -> list[str]:
    return ["a", "b"]


# Encapsulate locked one-time initialization:
lazy_var: AtomicVar[list[str] | None] = AtomicVar(None)
with lazy_var.lock:
    if not lazy_var:
        lazy_var.set(load_items())
```

## Validated String Templates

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

  Simultaneously replaces multiple non-overlapping substrings `(start, end, new_text)` in
  `text`. Raises `ValueError` on negative, reversed, or overlapping ranges.

## Upgrading from v3.1.0

`v3.2.0` drops end-of-life Python 3.10 (`strif==3.1.0` is the final release supporting
3.10), fixes `clean_alphanum_hash()` / `file_mtime_hash()` length truncation (which changes
truncated cache keys), rejects binary inputs in `is_truthy(..., strict=True)`, and tightens
`StringTemplate`, `AtomicVar`, and file-operation validation.

See the full migration details and pre-`3.2.0` cache-key compatibility helper in the
[v3.2.0 release notes](https://github.com/jlevy/strif/releases/tag/v3.2.0) (and
[GitHub Releases](https://github.com/jlevy/strif/releases)).

## FAQ

### Why bother, if it’s so small?

Small utilities are where subtle bugs hide—and where both humans and coding agents spend
hours re-solving the same problems. Writing atomic file replacement with cross-platform
cleanup, case-insensitive sortable IDs, safe backup rotation, or cross-platform file
locking from scratch repeatedly hits the same edge cases: partial writes on crash,
Windows rename and permission races, symlink traps, `flock` silently degrading to
host-local on NFS, or `fcntl` dropping locks across threads.

With `strif`, humans and coding agents get vetted, zero-dependency implementations they
can adopt in one import instead of re-implementing and debugging those edge cases in every
project. Because the whole library is \~5,000 lines of pure standard-library Python across
6 modules with zero runtime dependencies, a developer or agent can audit the relevant
module in minutes—or copy a standalone file like `mkdir_lock.py` directly if they prefer
not to add a dependency.

### Are there other libraries that offer these utilities?

Yes, for parts of the library:

- **Standard library:** `textwrap.shorten()` covers word-aware truncation (though `strif`
  also offers `abbrev_list()` and `single_line()`), and `tempfile` and `hashlib` provide
  the underlying primitives `strif` wraps ergonomically.
- **General utility suites:** [boltons](https://github.com/mahmoud/boltons) covers a much
  broader set of utilities; `strif` is intentionally much smaller and focused on everyday
  strings, IDs, hashing, atomic files, and file locking.
- **Atomic writes:** [atomicwrites](https://github.com/untitaker/python-atomicwrites) is
  similar to `atomic_output_file()` but is no longer maintained.
- **File locking:** Libraries like `filelock` and `portalocker` wrap OS advisory locks
  (`flock`/`fcntl`/`LockFileEx`), which carry NFS/FUSE silent host-local fallbacks,
  `lockd` wedge risks, and thread/unlink traps. `strif.mkdir_lock` provides a
  `flock`-free, pure-stdlib filesystem mutex instead (see
  [docs/mkdir-lock-reference.md](docs/mkdir-lock-reference.md)).

### Is it tested and mature?

The core string, hashing, ID, and atomic-write utilities have been used in production for
years; `move_file()` and backup rotation were hardened in `v3.2.0`, and `mkdir_lock()`
adds cross-platform filesystem locking with the `mkdir_lock/v1.0` format and protocol
specification. All 50 public exports are covered by a cross-platform test suite including
multi-process stress tests, fault injection, and isolated README example execution. CI
runs linting, type checking (BasedPyright, Ruff, codespell), and packaged sdist and wheel
verification on Linux, and runs the test suite across Linux (Python 3.11–3.15), macOS, and
Windows.

* * *

## Development

For cross-platform file locking research and protocol details, see
[mkdir-lock-reference.md](docs/mkdir-lock-reference.md).

For how to install uv and Python, see [installation.md](docs/installation.md).

For development workflows, see [development.md](docs/development.md).

For instructions on publishing to PyPI, see [publishing.md](docs/publishing.md).

* * *

*This project was built from
[simple-modern-uv](https://github.com/jlevy/simple-modern-uv).*

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
