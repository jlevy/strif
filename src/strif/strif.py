"""
Strif is a compact (~1,700 loc) library of string and file utilities
for Python 3.11+.

File-operation concurrency contract: atomic writes, backups, and moves are safe
for a single writer with concurrent readers (readers observe either the old or
new target; backup rotation and directory replacement have a brief visibility
gap while the prior target is displaced). Cross-device moves assume no
concurrent writer is mutating the source while it is being copied and removed.

More information: https://github.com/jlevy/strif
"""

import atexit
import base64
import errno
import hashlib
import importlib
import math
import numbers
import os
import random
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import warnings
from collections.abc import Callable, Generator, Sequence, Sized
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

_fcntl: Any
if sys.platform != "win32":
    try:
        import fcntl as _fcntl
    except ImportError:
        _fcntl = None
else:
    _fcntl = None

__all__ = (
    "DEV_NULL",
    "iso_timestamp",
    "format_iso_timestamp",
    "new_uid",
    "new_timestamped_uid",
    "clean_alphanum",
    "clean_alphanum_hash",
    "file_mtime_hash",
    "base36_encode",
    "HashAlgorithm",
    "Hash",
    "hash_string",
    "hash_file",
    "abbrev_str",
    "abbrev_list",
    "single_line",
    "is_quotable",
    "quote_if_needed",
    "is_truthy",
    "move_to_backup",
    "copy_to_backup",
    "move_file",
    "make_parent_dirs",
    "atomic_output_file",
    "atomic_write_text",
    "atomic_write_bytes",
    "temp_output_file",
    "temp_output_dir",
    "copyfile_atomic",
    "copytree_atomic",
    "rmtree_or_file",
    "chmod_native",
    "lenb",
    "ensure_str",
    "ensure_bytes",
)

# A pre-opened handle to /dev/null (closed at interpreter exit to avoid ResourceWarning).
DEV_NULL = open(os.devnull, "wb")
atexit.register(DEV_NULL.close)

BACKUP_SUFFIX = ".bak"
TIMESTAMP_VAR = "{timestamp}"
DEFAULT_BACKUP_SUFFIX = f"{TIMESTAMP_VAR}{BACKUP_SUFFIX}"

_BASE36_CHARS = "0123456789abcdefghijklmnopqrstuvwxyz"
_BASE36_RADIX = len(_BASE36_CHARS)
_BASE36_BITS_PER_CHAR = math.log2(_BASE36_RADIX)
_DEFAULT_CLEAN_HASH_MAX_LEN = 64
_DEFAULT_ABBREV_MAX_LEN = 80
_DEFAULT_ABBREV_LIST_MAX_ITEMS = 10
_DEFAULT_ABBREV_ITEM_MAX_LEN = 40

_RANDOM = random.SystemRandom()
_NON_ALPHANUM_CHARS = re.compile(r"[^a-z0-9]+", re.IGNORECASE | re.ASCII)
_QUOTABLE_RE = re.compile(r"[^\w@%+=:,./~-]")
_TRUTHY_STRINGS = frozenset({"true", "1", "yes", "on", "y"})
_FALSY_STRINGS = frozenset({"false", "0", "no", "off", "n", ""})


# Timestamps


def iso_timestamp(microseconds: bool = True) -> str:
    """
    ISO 8601 timestamp. Includes the Z for clarity that it is UTC.

    Example with microseconds: 2015-09-12T08:41:12.397217Z
    Example without microseconds: 2015-09-12T08:41:12Z
    """
    timespec = "microseconds" if microseconds else "seconds"
    return datetime.now(UTC).isoformat(timespec=timespec).replace("+00:00", "Z")


def format_iso_timestamp(datetime_obj: datetime, microseconds: bool = True) -> str:
    """
    Format a datetime as an ISO 8601 UTC timestamp with a trailing `Z`.

    Naive `datetime` objects are interpreted in the local system timezone by
    `datetime.astimezone()`; pass a timezone-aware `datetime` for deterministic UTC output.

    Example with microseconds: 2015-09-12T08:41:12.397217Z
    Example without microseconds: 2015-09-12T08:41:12Z
    """
    timespec = "microseconds" if microseconds else "seconds"
    return datetime_obj.astimezone(UTC).isoformat(timespec=timespec).replace("+00:00", "Z")


# Identifiers and base36 encodings


def new_uid(bits: int = 64) -> str:
    """
    A random alphanumeric value with at least the specified bits of randomness. We use base 36,
    i.e., not case sensitive. Note this makes it suitable for filenames even on case-insensitive disks.
    Uses `random.SystemRandom()` for randomness.
    """
    if bits <= 0:
        raise ValueError(f"bits must be positive, got {bits}")
    length = math.ceil(bits / _BASE36_BITS_PER_CHAR)
    return "".join(_RANDOM.choices(_BASE36_CHARS, k=length))


def new_timestamped_uid(bits: int = 32) -> str:
    """
    A unique id that begins with a fixed-width UTC ISO timestamp followed by 6-digit microseconds
    and bits of randomness. Sorts lexically by creation time while remaining unique.

    Example: 20150912T084555Z-378465-43vtwbx
    """
    now = datetime.now(UTC)
    return f"{now:%Y%m%dT%H%M%SZ}-{now.microsecond:06d}-{new_uid(bits)}"


def clean_alphanum(string: str, max_length: int | None = None) -> str:
    """
    Convert a string to a clean, readable identifier that includes the (first) alphanumeric
    characters of the given string, replacing non-alphanumeric characters with underscores.

    This mapping is for readability only, and so can easily have collisions on different inputs.
    """
    if max_length is not None and max_length < 0:
        raise ValueError(f"max_length must be non-negative, got {max_length}")
    return _NON_ALPHANUM_CHARS.sub("_", string)[:max_length]


def clean_alphanum_hash(
    string: str,
    max_length: int = _DEFAULT_CLEAN_HASH_MAX_LEN,
    max_hash_len: int | None = None,
) -> str:
    """
    Convert a string to a clean, readable identifier that includes the (first) alphanumeric
    characters of the given string. Result is a string of length at most `max_length`,
    unless `max_length` is so short that the base36 SHA1 hash won't fit.

    Example: clean_alphanum_hash("foo")
      -> 'foo_1e6gpc3ehk0mu2jqu8cg42g009s796b'

    This includes a base36 SHA1 hash so collisions are unlikely.
    """
    if max_length < 0:
        raise ValueError(f"max_length must be non-negative, got {max_length}")
    hash_str = hash_string(string, algorithm="sha1").base36
    if max_hash_len is not None:
        if max_hash_len <= 0:
            raise ValueError(f"max_hash_len must be positive, got {max_hash_len}")
        hash_str = hash_str[:max_hash_len]

    # Reserve 1 character for the "_" separator between prefix and hash.
    prefix_len = max_length - len(hash_str) - 1
    if prefix_len <= 0:
        return hash_str
    clean_str = clean_alphanum(string, max_length=prefix_len)
    if not clean_str:
        return hash_str
    return f"{clean_str}_{hash_str}"


def file_mtime_hash(path: str | Path) -> str:
    """
    An imperfect but fast hash to detect file modifications via high-resolution
    modification time. Hashes the file name, size, and modification time,
    and these are preserved in the prefix to help with sorting or debugging.

    Example: file_mtime_hash("foo.txt")
      -> 'foo_txt_1725_1732233268408136030_d1rgdwjlr29083zgd96ws9wq1807mps'

    This is not guaranteed to be perfect like a content hash, but works for simple
    use cases. Uses nanosecond precision via `st_mtime_ns`.
    """
    path = Path(path)
    st = path.stat()
    key = f"{path.name}-{st.st_size}-{st.st_mtime_ns}"
    return clean_alphanum_hash(key, max_length=_DEFAULT_CLEAN_HASH_MAX_LEN)


def base36_encode(n: int) -> str:
    """
    Base 36 encode a non-negative integer.
    """
    if n < 0:
        raise ValueError(f"base36_encode requires a non-negative integer, got {n}")
    if n == 0:
        return "0"
    digits: list[str] = []
    while n > 0:
        n, remainder = divmod(n, _BASE36_RADIX)
        digits.append(_BASE36_CHARS[remainder])
    return "".join(reversed(digits))


HashAlgorithm = Literal["sha1", "sha256", "sha384", "sha512", "md5", "blake2b", "blake2s"]
"""Common hash algorithms, for autocompletion. Any name `hashlib` accepts also works."""


@dataclass(frozen=True)
class Hash:
    """
    A simple, flexible hash format. Includes the algorithm used to compute it and
    can convert to hex, base64, base36, or a prefixed format that includes the
    algorithm name.

    Base 36 format is good for short, friendly identifiers. Length of a SHA1 hash
    in base36 is up to 31 chars.

    Examples:
      hash_string("foo").value
      -> b'\\x0b\\xee\\xc7\\xb5\\xea?\\x0f\\xdb\\xc9]\\r\\xd4\\x7f<[\\xc2u\\xda\\x8a3'
      hash_string("foo").base64
      -> 'C+7Hteo/D9vJXQ3UfzxbwnXaijM='
      hash_string("foo").base36
      -> '1e6gpc3ehk0mu2jqu8cg42g009s796b'
    """

    algorithm: str
    value: bytes

    @property
    def hex(self) -> str:
        return self.value.hex()

    @property
    def base64(self) -> str:
        return base64.b64encode(self.value).decode("utf-8")

    @property
    def base36(self) -> str:
        return base36_encode(int.from_bytes(self.value, byteorder="big"))

    @property
    def with_prefix(self) -> str:
        return f"{self.algorithm}:{self.hex}"


def hash_string(string: str, algorithm: HashAlgorithm | str = "sha1") -> Hash:
    """
    Flexible hash of a string.
    """
    hasher = hashlib.new(algorithm)
    hasher.update(string.encode("utf-8"))
    return Hash(hasher.name, hasher.digest())


def hash_file(file_path: str | Path, algorithm: HashAlgorithm | str = "sha1") -> Hash:
    """
    Hash the content of a file.
    """
    file_path = Path(file_path)
    with file_path.open("rb") as file:
        hasher = hashlib.file_digest(file, algorithm)
    return Hash(hasher.name, hasher.digest())


# Abbreviations and formatting


def abbrev_str(
    string: str, max_len: int | None = _DEFAULT_ABBREV_MAX_LEN, indicator: str = "…"
) -> str:
    """
    Abbreviate a string, adding an indicator like an ellipsis if required. Set `max_len` to
    None or 0 not to truncate items.

    Note this function predates `textwrap.shorten()`, which is now in the standard library.
    You may want to use that instead.
    """
    if max_len is not None and max_len < 0:
        raise ValueError(f"max_len must be non-negative, got {max_len}")
    if not string or not max_len or len(string) <= max_len:
        return string
    if max_len <= len(indicator):
        return string[:max_len]
    return string[: max_len - len(indicator)] + indicator


def abbrev_list(
    items: Sequence[Any],
    max_items: int = _DEFAULT_ABBREV_LIST_MAX_ITEMS,
    item_max_len: int | None = _DEFAULT_ABBREV_ITEM_MAX_LEN,
    joiner: str = ", ",
    indicator: str = "…",
) -> str:
    """
    Abbreviate a sequence, truncating each element and adding an indicator at the end if the
    whole sequence was truncated. Set `item_max_len` to None or 0 not to truncate items.
    """
    if max_items < 0:
        raise ValueError(f"max_items must be non-negative, got {max_items}")
    if not items:
        return str(items)
    shortened = [
        abbrev_str(str(item), max_len=item_max_len, indicator=indicator)
        for item in items[:max_items]
    ]
    if len(items) > max_items:
        shortened.append(indicator)
    return joiner.join(shortened)


def single_line(text: str) -> str:
    """
    Convert newlines and other whitespace to spaces.
    """
    return re.sub(r"\s+", " ", text).strip()


def is_quotable(s: str) -> bool:
    """
    Does this string need to be quoted? Same as the logic used by `shlex.quote()`
    (including quoting empty strings) with the addition of `~`, which generally
    does not need quoting for display.
    """
    return not s or bool(_QUOTABLE_RE.search(s))


def quote_if_needed(
    arg: Any,
    to_str: Callable[[Any], str] = str,
    quote: Callable[[Any], str] = repr,
    is_quotable: Callable[[str], bool] = is_quotable,
) -> str:
    """
    A friendly way to format a `Path` or string for display, adding quotes only
    if needed for clarity. Intended for brevity and readability, not as a
    parsable format.

    Quotes strings similarly to `shlex.quote()`, so is mostly compatible with
    shell quoting rules. By default, uses `str()` on non-string objects and
    `repr()` for quoting, so is compatible with Python.
    ```
    print(quote_if_needed("foo")) -> foo
    print(quote_if_needed("item_3")) -> item_3
    print(quote_if_needed("foo bar")) -> 'foo bar'
    print(quote_if_needed("!foo")) -> '!foo'
    print(quote_if_needed("")) -> ''
    print(quote_if_needed(None)) -> None
    print(quote_if_needed(Path("file.txt"))) -> file.txt
    print(quote_if_needed(Path("my file.txt"))) -> 'my file.txt'
    print(quote_if_needed("~/my/path/file.txt")) -> ~/my/path/file.txt
    ```

    For true shell compatibility, use `shlex.quote()` instead. But note
    `shlex.quote()` can be confusingly ugly because of shell quoting rules:
    ```
    print(quote_if_needed("it's a string")) -> "it's a string"
    print(shlex.quote("it's a string")) -> 'it'"'"'s a string'
    ```

    Can pass in `to_str` and `quote` functions to customize this behavior.
    """
    if not isinstance(arg, (str, Path)):
        return to_str(arg)

    text = str(arg) if isinstance(arg, Path) else arg
    if is_quotable(text):
        return quote(text)
    return to_str(text)


def is_truthy(value: Any, strict: bool = True) -> bool:
    """
    True for all common string and non-string values for true. Useful for parsing
    string values or command line arguments. (`distutils.util.strtobool` was similar
    but is deprecated and only handled strings.)

    Strings:
      True values: `"true"`, `"1"`, `"yes"`, `"on"`, `"y"` (stripped, case insensitive)
      False values: `"false"`, `"0"`, `"no"`, `"off"`, `"n"`, `""` (stripped, case insensitive)
    Sized values (lists, tuples, sets, dicts; excluding `bytes`/`bytearray`/`memoryview`): `len(value) > 0`
    Numbers (`numbers.Number`): Anything `!= 0` is True
    Booleans: Same as input

    If `strict` is True, raises `ValueError` for anything else.
    If `strict` is False, defaults to `bool()`.
    """
    raw_value: Any = value
    if value is None:
        return False
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in _TRUTHY_STRINGS:
            return True
        if normalized in _FALSY_STRINGS:
            return False
    elif isinstance(value, bool):
        return value
    elif isinstance(value, numbers.Number):
        return bool(value)
    elif isinstance(value, Sized) and not isinstance(value, (bytes, bytearray, memoryview)):
        return len(value) > 0

    if strict:
        raise ValueError(f"Could not convert type {type(raw_value)} to boolean: {raw_value!r}")

    return bool(raw_value)


# File operations


_LINK_UNSUPPORTED_ERRNOS = frozenset(
    {
        errno.EPERM,
        errno.EACCES,
        errno.ENOTSUP,
        getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
        errno.EMLINK,
        getattr(errno, "ENOSYS", errno.ENOTSUP),
    }
)
_LINK_UNSUPPORTED_WINERRORS = frozenset({1, 50})  # ERROR_INVALID_FUNCTION, ERROR_NOT_SUPPORTED
_NOREPLACE_UNSUPPORTED_ERRNOS = frozenset(
    {
        errno.ENOTSUP,
        getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
        getattr(errno, "ENOSYS", errno.ENOTSUP),
        errno.EINVAL,
    }
)
_NO_CLOBBER_COLLISION_ERRNOS = frozenset(
    {errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR, errno.EACCES}
)
_XATTR_IGNORE_ERRNOS = frozenset(
    err
    for err in (
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOSYS", None),
        getattr(errno, "ENODATA", None),
        errno.EPERM,
        errno.EACCES,
        errno.EINVAL,
    )
    if err is not None
)
_DARWIN_AT_FDCWD, _DARWIN_RENAME_EXCL = -2, 4
_LINUX_AT_FDCWD, _LINUX_RENAME_NOREPLACE = -100, 1
_DEFAULT_NAME_MAX = 255


def _validate_no_nul(path: str | Path, param_name: str = "path") -> None:
    if "\x00" in os.fspath(path):
        raise ValueError(f"Invalid {param_name} (embedded null byte)")


def _validate_suffix(suffix: str, param_name: str, *, allow_empty: bool = False) -> None:
    if not allow_empty and not suffix:
        raise ValueError(f"Empty {param_name}")
    if "/" in suffix or "\\" in suffix or "\x00" in suffix:
        raise ValueError(f"Invalid {param_name} (must not contain path separators): {suffix!r}")


def _expand_backup_suffix(backup_suffix: str) -> str:
    return (
        backup_suffix.replace(TIMESTAMP_VAR, new_timestamped_uid())
        if TIMESTAMP_VAR in backup_suffix
        else backup_suffix
    )


def _is_junction(path: str | Path) -> bool:
    """Return True if `path` is a Windows directory junction (reparse mount point)."""
    isjunction: Any = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        return bool(isjunction(path))
    if os.name != "nt":
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(
        getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        and getattr(st, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0)
    )


def _create_junction(src: Path, dst: Path) -> None:
    """Recreate Windows directory junction `src` at `dst` without touching its target."""
    winapi: Any = importlib.import_module("_winapi")
    if os.path.exists(src):
        target = os.path.realpath(src)
    else:
        target = os.readlink(src)
        if len(target) > 5 and target.startswith("\\\\?\\") and target[5] == ":":
            target = target[4:]
    winapi.CreateJunction(target, str(dst))


def _same_inode(a_stat: os.stat_result, path: Path) -> bool:
    try:
        return os.path.samestat(a_stat, os.lstat(path))
    except OSError:
        return False


def _rename_took_effect(src: Path, src_stat: os.stat_result, dest: Path) -> bool:
    """Return True if `src -> dest` already succeeded on disk before an exception arrived."""
    return _same_inode(src_stat, dest) and not _same_inode(src_stat, src)


def _same_parent_dir(a: Path, b: Path) -> bool:
    if a.parent.resolve() == b.parent.resolve():
        return True
    try:
        return os.path.samestat(os.stat(a.parent), os.stat(b.parent))
    except OSError:
        return False


def _format_recovery_paths(*paths: Path | None) -> str:
    surviving = [quote_if_needed(p) for p in paths if p is not None and os.path.lexists(p)]
    return f"; surviving recovery paths: {', '.join(surviving)}" if surviving else ""


def _make_sibling_temp_path(target: Path, suffix: str, *, hidden: bool = True) -> Path:
    """
    Create a unique sibling path next to `target` whose UTF-8 byte length stays within
    the filesystem's `PC_NAME_MAX` limit without splitting multi-byte UTF-8 characters.
    """
    name_max = _DEFAULT_NAME_MAX
    pathconf: Any = getattr(os, "pathconf", None)
    if pathconf is not None:
        cur = target.parent
        while True:
            try:
                val: int = pathconf(cur, "PC_NAME_MAX")
                if val > 0:
                    name_max = val
                break
            except OSError:
                if cur.parent == cur:
                    break
                cur = cur.parent

    uid = new_uid()
    tail = f".{uid}{suffix}" if hidden else f"{uid}{suffix}"
    max_stem = name_max - (1 if hidden else 0) - len(tail.encode("utf-8"))
    if max_stem <= 0:
        stem = ""
    else:
        try:
            encoded = target.name.encode("utf-8")
            stem = (
                target.name
                if len(encoded) <= max_stem
                else encoded[:max_stem].decode("utf-8", errors="ignore")
            )
        except UnicodeEncodeError:
            stem = os.fsdecode(os.fsencode(target.name)[:max_stem])
    name = (f".{stem}{tail}" if stem else f".{uid}{suffix}") if hidden else f"{stem}{tail}"
    return target.with_name(name)


def _displace_path(dest: Path) -> Path:
    orig_stat = os.lstat(dest)
    displaced = _make_sibling_temp_path(dest, ".old", hidden=True)
    try:
        os.replace(dest, displaced)
    except BaseException as err:
        if _rename_took_effect(dest, orig_stat, displaced):
            _restore_displaced(displaced, dest, err)
        raise
    return displaced


def _cleanup_displaced(path: Path | None) -> None:
    """Remove a post-commit displaced `.old` entry, warning instead of silently ignoring failures."""
    if path is None or not os.path.lexists(path):
        return
    try:
        rmtree_or_file(path, ignore_errors=False)
    except OSError as exc:
        warnings.warn(
            f"Failed to clean up displaced path {quote_if_needed(path)}: {exc}",
            RuntimeWarning,
            stacklevel=3,
        )


def _rename_noreplace_posix(src: Path, dest: Path) -> None:
    """
    Atomically rename `src` to `dest` on POSIX without overwriting an existing target.
    Raises `FileExistsError` on collision (including an empty directory) and `OSError`
    (e.g. `EXDEV`, `ENOTSUP`, `EINVAL`, `ENOSYS`) if unsupported or failed.
    """
    src_bytes = os.fsencode(src)
    dest_bytes = os.fsencode(dest)
    if b"\x00" in src_bytes or b"\x00" in dest_bytes:
        raise ValueError("embedded null byte")

    try:
        import ctypes
    except ImportError as e:
        raise OSError(
            errno.ENOTSUP, "Atomic no-replace rename requires ctypes on this platform", str(dest)
        ) from e

    libc = ctypes.CDLL(None, use_errno=True)
    rename_fn: Any = None
    at_fdcwd, flags = 0, 0
    if sys.platform == "darwin":
        rename_fn = getattr(libc, "renameatx_np", None)
        at_fdcwd, flags = _DARWIN_AT_FDCWD, _DARWIN_RENAME_EXCL
    elif sys.platform.startswith("linux"):
        rename_fn = getattr(libc, "renameat2", None)
        at_fdcwd, flags = _LINUX_AT_FDCWD, _LINUX_RENAME_NOREPLACE

    if rename_fn is None:
        raise OSError(
            errno.ENOTSUP, "Atomic no-replace rename is not supported on this platform", str(dest)
        )

    rename_fn.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    rename_fn.restype = ctypes.c_int
    ctypes.set_errno(0)
    if rename_fn(at_fdcwd, src_bytes, at_fdcwd, dest_bytes, flags) == 0:
        return

    err = ctypes.get_errno()
    if err == errno.EEXIST or (
        err in (errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR) and os.path.lexists(dest)
    ):
        raise FileExistsError(err, os.strerror(err), str(dest))
    raise OSError(err, os.strerror(err), str(src), None, str(dest))


def _publish_no_clobber(src: Path, dest: Path) -> None:
    """
    Publish `src` to `dest` without overwriting any existing or concurrently created target.
    Raises `FileExistsError` on collision while leaving both `src` and `dest` intact.
    Uses `os.rename()` on Windows and native `RENAME_NOREPLACE`/`RENAME_EXCL` on POSIX,
    falling back on POSIX when unsupported to `os.link()` (files), `os.symlink()` (symlinks),
    or exclusive `os.mkdir()` + `os.rename()` (directories).
    """
    if os.name == "nt":
        _validate_no_nul(src, "src")
        _validate_no_nul(dest, "dest")
        if os.path.lexists(dest):
            raise FileExistsError(f"Destination file already exists: {quote_if_needed(dest)}")
        try:
            os.rename(src, dest)
        except FileExistsError:
            raise
        except OSError as e:
            if e.errno in _NO_CLOBBER_COLLISION_ERRNOS and os.path.lexists(dest):
                raise FileExistsError(
                    f"Destination file already exists: {quote_if_needed(dest)}"
                ) from e
            raise
        return

    try:
        _rename_noreplace_posix(src, dest)
        return
    except FileExistsError:
        raise
    except OSError as e:
        if e.errno not in _NOREPLACE_UNSUPPORTED_ERRNOS:
            raise
        fallback_err = e

    src_stat = os.lstat(src)
    if stat.S_ISREG(src_stat.st_mode):
        link_fn: Any = getattr(os, "link", None)
        if link_fn is None:
            raise OSError(
                errno.ENOTSUP, "Atomic no-replace move is not supported on this platform", str(dest)
            ) from fallback_err
        link_fn(src, dest)
        try:
            os.unlink(src)
        except FileNotFoundError:
            pass
    elif stat.S_ISLNK(src_stat.st_mode):
        os.symlink(os.readlink(src), dest, target_is_directory=src.is_dir())
        try:
            os.unlink(src)
        except FileNotFoundError:
            pass
    elif stat.S_ISDIR(src_stat.st_mode):
        # Exclusive mkdir reserves dest; POSIX rename() only replaces dest while it stays empty.
        os.mkdir(dest)
        try:
            os.rename(src, dest)
        except BaseException as rename_err:
            if not _rename_took_effect(src, src_stat, dest):
                try:
                    os.rmdir(dest)
                except OSError:
                    pass
            if isinstance(rename_err, OSError) and rename_err.errno in (
                errno.ENOTEMPTY,
                errno.EEXIST,
                errno.ENOTDIR,
            ):
                raise FileExistsError(
                    f"Destination directory already exists: {quote_if_needed(dest)}"
                ) from rename_err
            raise
    else:
        raise fallback_err


def _restore_no_clobber(src: Path, dest: Path) -> bool:
    """Move private recovery path `src` back to `dest` only if `dest` does not exist."""
    try:
        _publish_no_clobber(src, dest)
        return True
    except FileExistsError:
        return False


def _raise_or_note_rollback_error(
    orig_err: BaseException | None,
    err_errno: int,
    message: str,
    filename: str,
    cause: BaseException | None = None,
) -> None:
    """Report a rollback failure, attaching a note instead of replacing non-Exception BaseExceptions."""
    if orig_err is not None and not isinstance(orig_err, Exception):
        orig_err.add_note(message)
        return
    raise OSError(err_errno, message, filename) from (orig_err if orig_err is not None else cause)


def _restore_displaced(
    displaced: Path | None,
    dest: Path,
    orig_err: BaseException | None = None,
    *extra_recovery: Path | None,
) -> bool:
    if displaced is None:
        return True
    try:
        restored = _restore_no_clobber(displaced, dest)
    except OSError as rollback_err:
        note = _format_recovery_paths(displaced, dest, *extra_recovery)
        prefix = f"Rollback failed after error ({orig_err})" if orig_err else "Rollback failed"
        _raise_or_note_rollback_error(
            orig_err,
            rollback_err.errno or errno.EIO,
            f"{prefix}: {rollback_err}{note}",
            str(dest),
            cause=rollback_err,
        )
        return False
    if not restored:
        note = _format_recovery_paths(displaced, dest, *extra_recovery)
        prefix = f"Move failed ({orig_err}); " if orig_err else "Rollback failed: "
        msg = (
            f"{prefix}{quote_if_needed(dest)} was occupied during rollback, "
            f"prior entry preserved at {quote_if_needed(displaced)}{note}"
        )
        _raise_or_note_rollback_error(orig_err, errno.EEXIST, msg, str(dest))
        return False
    return True


def _rollback_moved_backup(
    dest: Path,
    backup_path: Path,
    installed_stat: os.stat_result,
    displaced_backup: Path | None,
    orig_err: BaseException,
) -> None:
    if not _same_inode(installed_stat, backup_path):
        note = _format_recovery_paths(backup_path, displaced_backup)
        _raise_or_note_rollback_error(
            orig_err,
            errno.EEXIST if os.path.lexists(backup_path) else errno.ENOENT,
            f"Move failed ({orig_err}); {quote_if_needed(backup_path)} changed or disappeared "
            f"before {quote_if_needed(dest)} could be restored{note}",
            str(backup_path),
        )
        return
    if _restore_displaced(backup_path, dest, orig_err, displaced_backup):
        _restore_displaced(displaced_backup, backup_path, orig_err)


def _replace_with_recovery(staged: Path, dest: Path, *, allow_dir_replace: bool) -> None:
    """
    Replace `dest` with `staged`, displacing `dest` to a recoverable sibling path whenever
    either side is a non-symlink directory and `dest` exists.
    """
    staged_stat = os.lstat(staged)
    dest_is_dir = dest.is_dir() and not dest.is_symlink()
    staged_is_dir = stat.S_ISDIR(staged_stat.st_mode)

    if dest_is_dir and not allow_dir_replace:
        raise FileExistsError(f"Destination is a directory: {quote_if_needed(dest)}")
    if staged_is_dir and not dest_is_dir and os.path.lexists(dest) and not allow_dir_replace:
        raise FileExistsError(f"Destination exists and is not a directory: {quote_if_needed(dest)}")

    displaced: Path | None = None
    if dest_is_dir or (staged_is_dir and os.path.lexists(dest)):
        try:
            displaced = _displace_path(dest)
        except FileNotFoundError:
            displaced = None

    try:
        staged.replace(dest)
    except BaseException as err:
        if _rename_took_effect(staged, staged_stat, dest):
            _cleanup_displaced(displaced)
            raise
        _restore_displaced(displaced, dest, err)
        raise
    _cleanup_displaced(displaced)


def _commit_with_backup(
    staged: Path,
    dest: Path,
    backup_path: Path | None,
    *,
    allow_dir_replace: bool,
) -> None:
    """
    Commit `staged` to `dest`, optionally rotating an existing `dest` to `backup_path`.
    Restores both `dest` and any pre-existing `backup_path` if commit fails before
    `staged -> dest` takes effect.
    """
    if backup_path is None:
        _replace_with_recovery(staged, dest, allow_dir_replace=allow_dir_replace)
        return

    staged_stat = os.lstat(staged)
    displaced_backup: Path | None = None
    moved_backup_stat: os.stat_result | None = None
    try:
        dest_stat: os.stat_result | None = os.lstat(dest)
    except FileNotFoundError:
        dest_stat = None

    if dest_stat is not None and not _same_inode(dest_stat, backup_path):
        if os.path.lexists(backup_path):
            try:
                displaced_backup = _displace_path(backup_path)
            except FileNotFoundError:
                displaced_backup = None
        try:
            dest.replace(backup_path)
            moved_backup_stat = dest_stat
        except BaseException as err:
            if _rename_took_effect(dest, dest_stat, backup_path):
                _rollback_moved_backup(dest, backup_path, dest_stat, displaced_backup, err)
                raise
            if isinstance(err, FileNotFoundError):
                _restore_displaced(displaced_backup, backup_path)
                displaced_backup = None
            else:
                _restore_displaced(displaced_backup, backup_path, err)
                raise

    try:
        _replace_with_recovery(staged, dest, allow_dir_replace=allow_dir_replace)
    except BaseException as err:
        if _rename_took_effect(staged, staged_stat, dest):
            _cleanup_displaced(displaced_backup)
            raise
        if moved_backup_stat is not None:
            _rollback_moved_backup(dest, backup_path, moved_backup_stat, displaced_backup, err)
        raise
    _cleanup_displaced(displaced_backup)


def _is_same_dir_entry(path_a: Path, path_b: Path, stat_a: os.stat_result) -> bool:
    """Return True if two same-inode paths in the same directory name the same directory entry."""
    if path_a.name == path_b.name:
        return True
    if stat_a.st_nlink <= 1:
        return True
    if path_a.name.casefold() != path_b.name.casefold():
        return False
    # On a case-sensitive FS, two hard links can differ only in case; check directory entries.
    try:
        entries = set(os.listdir(path_a.parent))
    except OSError:
        return False
    return not (path_a.name in entries and path_b.name in entries)


def _path_traverses_target(
    parent: Path,
    ancestor_canonical: Path,
    ancestor_lstat: os.stat_result | None,
) -> bool:
    """Walk `parent` component-by-component, expanding intermediate symlinks one hop at a time."""
    abs_parent = Path(os.getcwd()) / parent if not parent.is_absolute() else parent
    cur = Path(abs_parent.anchor)
    pending = list(abs_parent.parts[1:])
    hops = 0
    while pending:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            cur = cur.parent
            continue
        cur = cur / part
        if (ancestor_lstat is not None and _same_inode(ancestor_lstat, cur)) or (
            cur.parent.resolve(strict=False) / cur.name == ancestor_canonical
        ):
            return True
        if cur.is_symlink() and hops < 40:
            try:
                raw_target = Path(os.readlink(cur))
            except OSError:
                continue
            hops += 1
            if raw_target.is_absolute():
                cur = Path(raw_target.anchor)
                pending = [*raw_target.parts[1:], *pending]
            else:
                cur = cur.parent
                pending = [*raw_target.parts, *pending]
    return False


def _is_path_under(child: Path, ancestor: Path, ancestor_lstat: os.stat_result | None) -> bool:
    """
    Return True if `child` traverses `ancestor` (including through intermediate symlink aliases
    or symlinks leading out of `ancestor`) or resolves underneath a real directory at `ancestor`.
    """
    ancestor_canonical = ancestor.parent.resolve(strict=False) / ancestor.name
    if _path_traverses_target(child.parent, ancestor_canonical, ancestor_lstat):
        return True

    child_parent_res = child.parent.resolve(strict=False)
    if child_parent_res == ancestor_canonical or child_parent_res.is_relative_to(
        ancestor_canonical
    ):
        return True
    if (
        ancestor_lstat is not None
        and stat.S_ISDIR(ancestor_lstat.st_mode)
        and not _is_junction(ancestor)
    ):
        ancestor_res = ancestor.resolve(strict=False)
        if child_parent_res == ancestor_res or child_parent_res.is_relative_to(ancestor_res):
            return True
        for candidate in (child_parent_res, *child_parent_res.parents):
            try:
                if os.path.samestat(ancestor_lstat, os.stat(candidate)):
                    return True
            except OSError:
                continue
    return False


def _paths_overlap(
    src_path: Path,
    target_path: Path,
    src_stat: os.stat_result,
    *,
    check_same_entry: bool = True,
) -> bool:
    """Return True if mutating `target_path` would overwrite or alter lookup of `src_path`."""
    try:
        target_lstat: os.stat_result | None = os.lstat(target_path)
    except OSError:
        target_lstat = None

    if check_same_entry and _same_parent_dir(src_path, target_path):
        if src_path.name == target_path.name:
            return True
        if (
            target_lstat is not None
            and os.path.samestat(src_stat, target_lstat)
            and (src_path.name.casefold() == target_path.name.casefold() or src_stat.st_nlink == 1)
        ):
            return True

    if _is_path_under(src_path, target_path, target_lstat):
        return True
    if stat.S_ISDIR(src_stat.st_mode) and not _is_junction(src_path):
        return _is_path_under(target_path, src_path, src_stat)
    return False


def _move_same_inode_with_backup(
    src_path: Path, dest_path: Path, dest_stat: os.stat_result, backup_path: Path
) -> None:
    """Handle `move_file()` when `src_path` and `dest_path` are distinct hardlinks to one inode."""
    if _same_inode(dest_stat, backup_path):
        os.unlink(src_path)
        return

    bak_tmp = _make_sibling_temp_path(backup_path, ".partial", hidden=True)
    try:
        linked = False
        if stat.S_ISREG(dest_stat.st_mode) and hasattr(os, "link"):
            try:
                os.link(dest_path, bak_tmp)
                linked = True
            except OSError as e:
                if (
                    e.errno not in _LINK_UNSUPPORTED_ERRNOS
                    and getattr(e, "winerror", None) not in _LINK_UNSUPPORTED_WINERRORS
                ):
                    raise
        if not linked:
            _stage_copy(dest_path, bak_tmp, symlinks=True, preserve_mode=True)
        _replace_with_recovery(bak_tmp, backup_path, allow_dir_replace=True)
    except BaseException:
        rmtree_or_file(bak_tmp, ignore_errors=True)
        raise
    os.unlink(src_path)


def _copy_xattrs(src: Path, dst: Path, *, follow_symlinks: bool = True) -> None:
    """Copy extended attributes (including POSIX ACLs on Linux) where supported."""
    listxattr: Any = getattr(os, "listxattr", None)
    getxattr: Any = getattr(os, "getxattr", None)
    setxattr: Any = getattr(os, "setxattr", None)
    if listxattr is None or getxattr is None or setxattr is None:
        return
    try:
        names: list[str] = listxattr(src, follow_symlinks=follow_symlinks)
    except OSError as e:
        if e.errno in _XATTR_IGNORE_ERRNOS:
            return
        raise
    # Copy non-ACL xattrs before system.posix_acl_* so read-only ACLs never block user.* writes.
    for name in sorted(names, key=lambda n: n.startswith("system.posix_acl_")):
        try:
            setxattr(
                dst,
                name,
                getxattr(src, name, follow_symlinks=follow_symlinks),
                follow_symlinks=follow_symlinks,
            )
        except OSError as e:
            if e.errno not in _XATTR_IGNORE_ERRNOS:
                raise


def _copy_file_to_staged(
    source_path: Path,
    tmp_path: Path,
    *,
    preserve_mode: bool = False,
    follow_symlinks: bool = True,
) -> os.stat_result:
    st = os.stat(source_path) if follow_symlinks else os.lstat(source_path)
    if not follow_symlinks and stat.S_ISLNK(st.st_mode):
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(source_path))
    if stat.S_ISDIR(st.st_mode):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(source_path))
    if stat.S_ISFIFO(st.st_mode) or stat.S_ISSOCK(st.st_mode):
        raise shutil.SpecialFileError(f"`{source_path}` is a named pipe or socket")
    if tmp_path == Path(os.devnull):
        shutil.copyfile(source_path, tmp_path)
        return st

    if os.name == "posix":
        src_mode = stat.S_IMODE(st.st_mode) & 0o777
        # With preserve_mode=True, create exclusively at 0o600 (zero group exposure before ACLs);
        # with preserve_mode=False, let the kernel apply the process umask atomically.
        create_mode = 0o600 if preserve_mode else (src_mode | 0o200)
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, create_mode)
        try:
            created_mode = stat.S_IMODE(os.fstat(fd).st_mode)
            if not (created_mode & 0o200):
                os.fchmod(fd, 0o600 if preserve_mode else (created_mode | 0o200))
        finally:
            os.close(fd)
        shutil.copyfile(source_path, tmp_path)
        os.utime(tmp_path, ns=(st.st_atime_ns, st.st_mtime_ns))
        if preserve_mode:
            _copy_xattrs(source_path, tmp_path, follow_symlinks=follow_symlinks)
            os.chmod(tmp_path, stat.S_IMODE(st.st_mode))
        else:
            final_mode = created_mode & src_mode
            if final_mode != created_mode or not (created_mode & 0o200):
                os.chmod(tmp_path, final_mode)
    else:
        shutil.copyfile(source_path, tmp_path)
        os.utime(tmp_path, ns=(st.st_atime_ns, st.st_mtime_ns))
        if preserve_mode:
            os.chmod(tmp_path, stat.S_IMODE(st.st_mode))
    return st


def _stage_copy(
    source_path: Path,
    tmp_path: Path,
    *,
    symlinks: bool = False,
    preserve_mode: bool = False,
) -> None:
    if symlinks and _is_junction(source_path):
        _create_junction(source_path, tmp_path)
    elif symlinks and source_path.is_symlink():
        st = os.lstat(source_path)
        os.symlink(os.readlink(source_path), tmp_path, target_is_directory=source_path.is_dir())
        if os.utime in os.supports_follow_symlinks:
            try:
                os.utime(tmp_path, ns=(st.st_atime_ns, st.st_mtime_ns), follow_symlinks=False)
            except OSError:
                pass
    elif source_path.is_dir():
        if os.name == "posix":
            tmp_path.mkdir(mode=0o700)
        tmp_stat = os.lstat(tmp_path) if os.path.lexists(tmp_path) else None
        tmp_parent_res = tmp_path.parent.resolve(strict=False)
        junctions: list[tuple[Path, Path]] = []

        def _copy_entry(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> str:
            _copy_file_to_staged(
                Path(src), Path(dst), preserve_mode=True, follow_symlinks=not symlinks
            )
            return os.fspath(dst)

        def _ignore_entries(directory: str, names: list[str]) -> set[str]:
            dir_path = Path(directory)
            skipped: set[str] = set()
            for name in names:
                entry = dir_path / name
                if (tmp_stat is not None and _same_inode(tmp_stat, entry)) or (
                    name == tmp_path.name and dir_path.resolve(strict=False) == tmp_parent_res
                ):
                    skipped.add(name)
                elif symlinks and os.name == "nt" and _is_junction(entry):
                    junctions.append((entry, tmp_path / entry.relative_to(source_path)))
                    skipped.add(name)
            return skipped

        shutil.copytree(
            source_path,
            tmp_path,
            symlinks=symlinks,
            copy_function=_copy_entry,
            ignore=_ignore_entries,
            dirs_exist_ok=os.name == "posix",
        )
        for src_junc, dst_junc in junctions:
            _create_junction(src_junc, dst_junc)
    else:
        _copy_file_to_staged(
            source_path, tmp_path, preserve_mode=preserve_mode, follow_symlinks=not symlinks
        )


def move_to_backup(
    path: str | Path, backup_suffix: str | None = DEFAULT_BACKUP_SUFFIX
) -> Path | None:
    """
    Move the given file, symlink, or directory to the same name with a backup suffix,
    returning the created backup `Path` (or `None` if nothing was moved).
    If `path` doesn't exist or `backup_suffix` is `None`, do nothing.

    If `backup_suffix` is not supplied, move it to the extension `"{timestamp}.bak"`.
    In `backup_suffix`, the string `"{timestamp}"`, if present, is replaced by a
    `new_timestamped_uid()`, allowing unbounded timestamped backups.

    Important:
    Without `"{timestamp}"`, earlier backup files and directories, if they exist,
    will be clobbered!
    """
    _validate_no_nul(path, "path")
    if backup_suffix is None:
        return None
    _validate_suffix(backup_suffix, "backup_suffix")
    path = Path(path)
    if not os.path.lexists(path):
        return None

    backup_path = path.with_name(path.name + _expand_backup_suffix(backup_suffix))
    try:
        src_stat = os.lstat(path)
    except FileNotFoundError:
        return None
    if os.path.lexists(backup_path):
        try:
            bak_stat = os.lstat(backup_path)
        except FileNotFoundError:
            bak_stat = None
        if (
            bak_stat is not None
            and os.path.samestat(src_stat, bak_stat)
            and not _is_same_dir_entry(path, backup_path, src_stat)
        ):
            # Distinct hard link to the same inode: unlink `path` since `backup_path` holds it.
            os.unlink(path)
            return backup_path
    try:
        _replace_with_recovery(path, backup_path, allow_dir_replace=True)
    except FileNotFoundError:
        return None
    return backup_path


def copy_to_backup(
    path: str | Path,
    backup_suffix: str | None = DEFAULT_BACKUP_SUFFIX,
    symlinks: bool = False,
) -> Path | None:
    """
    Same as `move_to_backup()` but copies atomically instead of moving, preserving any
    existing backup if the copy fails. Preserves permissions, timestamps, and extended
    attributes (where supported) for both files and directories. Returns the created
    backup `Path` or `None`.

    By default (`symlinks=False`), dereferences symlinks so the backup captures a
    standalone snapshot of target contents (raising `FileNotFoundError` for a dangling
    symlink); pass `symlinks=True` to preserve symlinks as links.
    """
    _validate_no_nul(path, "path")
    if backup_suffix is None:
        return None
    _validate_suffix(backup_suffix, "backup_suffix")
    path = Path(path)
    if not os.path.lexists(path):
        return None
    if not symlinks and path.is_symlink():
        os.stat(path)

    backup_path = path.with_name(path.name + _expand_backup_suffix(backup_suffix))
    with atomic_output_file(backup_path, force=True) as tmp_path:
        _stage_copy(path, tmp_path, symlinks=symlinks, preserve_mode=True)
    return backup_path


def move_file(
    src_path: str | Path,
    dest_path: str | Path,
    keep_backup: bool = True,
    backup_suffix: str = DEFAULT_BACKUP_SUFFIX,
) -> None:
    """
    Move a file, symlink, or directory to `dest_path`, creating parent directories as needed
    and optionally keeping a backup of an existing destination via `move_to_backup()`.

    Validates that `src_path` exists and does not overlap `dest_path` or `backup_path` before
    mutating anything. Same-filesystem moves use atomic rename operations; cross-device moves
    (`EXDEV`) stage completely in the destination directory while keeping `dest_path` live,
    then commit atomically before removing `src_path`. When `keep_backup=False`, refuses to
    clobber an existing or concurrently created `dest_path`.

    Concurrency contract: safe for a single writer with concurrent readers (with
    `keep_backup=True` or directory replacement, `dest_path` is briefly absent during rotation).
    Cross-device moves assume no concurrent writer is mutating `src_path` during the copy.
    """
    _validate_no_nul(src_path, "src_path")
    _validate_no_nul(dest_path, "dest_path")
    src_path, dest_path = Path(src_path), Path(dest_path)

    if not os.path.lexists(src_path):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(src_path))
    if dest_path.name in ("", ".", ".."):
        raise ValueError(f"Invalid destination path: {quote_if_needed(dest_path)}")

    src_stat = os.lstat(src_path)
    src_is_real_dir = stat.S_ISDIR(src_stat.st_mode) and not _is_junction(src_path)
    dest_exists = os.path.lexists(dest_path)
    dest_stat: os.stat_result | None = None
    same_inode_dest = False
    if dest_exists:
        try:
            dest_stat = os.lstat(dest_path)
        except FileNotFoundError:
            dest_exists = False
        else:
            if _same_parent_dir(src_path, dest_path):
                if src_path.name == dest_path.name:
                    return
                # Case-only rename on case-insensitive FS (APFS/HFS+/NTFS): rename in place.
                # Distinguish two separate hard links differing only by case on case-sensitive FS.
                if os.path.samestat(src_stat, dest_stat) and _is_same_dir_entry(
                    src_path, dest_path, src_stat
                ):
                    os.replace(src_path, dest_path)
                    return
            if os.path.samestat(src_stat, dest_stat):
                same_inode_dest = True

    if src_is_real_dir and _is_path_under(dest_path, src_path, src_stat):
        raise ValueError(
            f"Cannot move directory {quote_if_needed(src_path)} into itself "
            f"({quote_if_needed(dest_path)})"
        )
    if dest_exists and _paths_overlap(src_path, dest_path, src_stat, check_same_entry=False):
        raise ValueError(
            f"Destination path {quote_if_needed(dest_path)} overlaps source "
            f"{quote_if_needed(src_path)}"
        )

    backup_path: Path | None = None
    if keep_backup:
        _validate_suffix(backup_suffix, "backup_suffix")
        candidate_backup = dest_path.with_name(
            dest_path.name + _expand_backup_suffix(backup_suffix)
        )
        if _paths_overlap(src_path, candidate_backup, src_stat, check_same_entry=True):
            if dest_exists:
                raise ValueError(
                    f"Backup path {quote_if_needed(candidate_backup)} overlaps source "
                    f"{quote_if_needed(src_path)}; pass keep_backup=False or a different "
                    f"backup_suffix"
                )
            # Destination is absent, so no backup is needed; publish via no-clobber so a
            # concurrently created destination raises FileExistsError instead of rotating over src.
            backup_path = None
        else:
            backup_path = candidate_backup
    elif dest_exists:
        raise FileExistsError(f"Destination file already exists: {quote_if_needed(dest_path)}")

    if same_inode_dest:
        assert backup_path is not None and dest_stat is not None
        _move_same_inode_with_backup(src_path, dest_path, dest_stat, backup_path)
        return

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if src_stat.st_dev == os.stat(dest_path.parent).st_dev:
        try:
            if backup_path is None:
                _publish_no_clobber(src_path, dest_path)
            else:
                _commit_with_backup(src_path, dest_path, backup_path, allow_dir_replace=True)
            return
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise

    # Cross-device move: stage completely next to dest_path while keeping dest_path live.
    staged = _make_sibling_temp_path(dest_path, ".partial", hidden=False)
    try:
        _stage_copy(src_path, staged, symlinks=True, preserve_mode=True)
        if backup_path is None:
            _publish_no_clobber(staged, dest_path)
        else:
            _commit_with_backup(staged, dest_path, backup_path, allow_dir_replace=True)
    except BaseException:
        rmtree_or_file(staged, ignore_errors=True)
        raise

    if src_is_real_dir:
        shutil.rmtree(src_path)
    else:
        os.unlink(src_path)


def make_parent_dirs(path: str | Path, mode: int = 0o777) -> Path:
    """
    Ensure parent directories of a file are created as needed.
    """
    path = Path(path)
    path.parent.mkdir(mode=mode, parents=True, exist_ok=True)
    return path


@contextmanager
def atomic_output_file(
    dest_path: str | Path,
    make_parents: bool = False,
    backup_suffix: str | None = None,
    tmp_suffix: str = ".partial",
    force: bool = False,
) -> Generator[Path, None, None]:
    """
    A context manager for convenience in writing a file, symlink, or directory atomically.
    Stages output at a sibling temporary path in the destination directory, then atomically
    replaces `dest_path` after the context exits cleanly, optionally backing up any prior
    target first.

    An incomplete file will never appear in its final location, and multiple simultaneous
    operations will never yield corrupt output in the final location. If an exception is
    raised inside the `with` block, the partial staging file is left in place for debugging
    and `dest_path` is untouched.

    With `backup_suffix`, the prior target is moved to a backup path before the new file is
    installed. Include `"{timestamp}"` in `backup_suffix` to keep unbounded timestamped
    backups instead of overwriting a single backup file.

    Enable `force` to allow replacing an existing directory (or replacing an existing file
    with a directory) without a backup.

    Example usage:
    ```
        with atomic_output_file("some-dir/my-final-output.txt") as temp_target:
            with open(temp_target, "w") as f:
                f.write("some contents")
    ```

    Additional notes:

    - **Visibility gap**: With `backup_suffix`, or when `force=True` replaces an existing
      directory, `dest_path` is briefly absent while the old target is moved or displaced
      before the new one is renamed into place. For file-over-file replacement without
      `backup_suffix`, the target is replaced directly via `Path.replace()`.
    - **Permissions**: Staged files inherit the process umask unless the caller sets
      permissions on `temp_target` before exiting the context.
    - **Crash durability**: This guarantees atomic visibility, not power-loss durability.
      For crash durability, call `f.flush()` and `os.fsync(f.fileno())` before closing.
    """
    _validate_no_nul(dest_path, "dest_path")
    dest_path = Path(dest_path)
    if dest_path == Path(os.devnull):
        yield dest_path
        return

    if dest_path.name in ("", ".", ".."):
        raise ValueError(f"Invalid destination path: {quote_if_needed(dest_path)}")
    _validate_suffix(tmp_suffix, "tmp_suffix", allow_empty=True)
    if backup_suffix is not None:
        _validate_suffix(backup_suffix, "backup_suffix")

    tmp_path = _make_sibling_temp_path(dest_path, tmp_suffix, hidden=False)
    if make_parents:
        make_parent_dirs(tmp_path)

    yield tmp_path

    # Not in a finally block so an exception inside the caller's `with` block does not
    # commit partial output and leaves tmp_path intact for inspection.
    if not os.path.lexists(tmp_path):
        raise OSError(
            f"Failure in writing file: {quote_if_needed(dest_path)}: "
            f"target file missing: {quote_if_needed(tmp_path)}"
        )

    backup_path = (
        dest_path.with_name(dest_path.name + _expand_backup_suffix(backup_suffix))
        if backup_suffix is not None
        else None
    )
    try:
        _commit_with_backup(tmp_path, dest_path, backup_path, allow_dir_replace=force)
    except BaseException:
        # Clean up staged temp output if commit itself failed.
        rmtree_or_file(tmp_path, ignore_errors=True)
        raise


def _open_for_mode(path: Path, file_mode: str, mode: int, encoding: str | None = None) -> Any:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)

    def _opener(p: str, _flags: int) -> int:
        return os.open(p, flags, mode)

    return open(path, file_mode, encoding=encoding, opener=_opener)


def atomic_write_text(
    dest_path: str | Path,
    text: str,
    make_parents: bool = False,
    backup_suffix: str | None = None,
    encoding: str = "utf-8",
    mode: int | None = None,
) -> None:
    """
    Atomically write a string to a file, so a partial or corrupt file never appears
    at `dest_path`. Convenience wrapper around `atomic_output_file()`.

    If `mode` is provided (e.g. `0o600`), creates the staged file with that mode
    and enforces it with `os.chmod()` before publishing.
    """
    with atomic_output_file(
        dest_path, make_parents=make_parents, backup_suffix=backup_suffix
    ) as tmp_path:
        if mode is not None and tmp_path != Path(os.devnull):
            with _open_for_mode(tmp_path, "w", mode, encoding=encoding) as f:
                f.write(text)
            os.chmod(tmp_path, mode)
        else:
            tmp_path.write_text(text, encoding=encoding)


def atomic_write_bytes(
    dest_path: str | Path,
    data: bytes,
    make_parents: bool = False,
    backup_suffix: str | None = None,
    mode: int | None = None,
) -> None:
    """
    Atomically write bytes to a file, so a partial or corrupt file never appears
    at `dest_path`. Convenience wrapper around `atomic_output_file()`.

    If `mode` is provided (e.g. `0o600`), creates the staged file with that mode
    and enforces it with `os.chmod()` before publishing.
    """
    with atomic_output_file(
        dest_path, make_parents=make_parents, backup_suffix=backup_suffix
    ) as tmp_path:
        if mode is not None and tmp_path != Path(os.devnull):
            with _open_for_mode(tmp_path, "wb", mode) as f:
                f.write(data)
            os.chmod(tmp_path, mode)
        else:
            tmp_path.write_bytes(data)


def _is_same_open_file_description(
    probe_fd: int | None, fd: int, orig_stat: os.stat_result
) -> bool:
    """
    Verify that `fd` still refers to the open file created by `temp_output_file()`.
    On POSIX, compares Open File Description identity against `probe_fd` (a `dup` of `fd`)
    by toggling `O_NONBLOCK`, so closing `fd` and reopening even the same path returns `False`.
    On non-POSIX platforms, falls back to `os.path.samestat()`.
    """
    if not os.path.samestat(orig_stat, os.fstat(fd)):
        return False
    o_nonblock: int = getattr(os, "O_NONBLOCK", 0)
    if probe_fd is None or _fcntl is None or not o_nonblock:
        return True
    probe_fl: int = _fcntl.fcntl(probe_fd, _fcntl.F_GETFL)
    fd_fl: int = _fcntl.fcntl(fd, _fcntl.F_GETFL)
    if fd_fl != probe_fl:
        return False
    toggled_fl = probe_fl ^ o_nonblock
    _fcntl.fcntl(probe_fd, _fcntl.F_SETFL, toggled_fl)
    try:
        return bool(_fcntl.fcntl(fd, _fcntl.F_GETFL) == toggled_fl)
    finally:
        try:
            _fcntl.fcntl(probe_fd, _fcntl.F_SETFL, probe_fl)
        except OSError:
            pass


@contextmanager
def temp_output_file(
    prefix: str = "tmp",
    suffix: str = "",
    dir: str | Path | None = None,
    make_parents: bool = False,
    always_clean: bool = False,
) -> Generator[tuple[int, Path], None, None]:
    """
    A context manager for creating a temporary file deleted on normal exit.

    This context manager owns the returned OS file descriptor `fd` and always closes it on
    exit (even on exception). On POSIX (when `fcntl` is available), exit verifies Open File
    Description identity so even closing `fd` and reopening the same path will not close the
    caller's new handle; on Windows, exit guards against different-file FD reuse via
    `os.path.samestat()`. Callers that need an independently owned handle should open `path`
    or call `os.dup(fd)`.

    Note: on POSIX with `fcntl`, an internal `os.dup(fd)` descriptor is held until context
    exit to perform the Open File Description check. Because that duplicate shares the same
    Open File Description, closing `fd` early inside the `with` block does not release
    `flock` locks or reclaim disk space for an unlinked file until the context exits, and
    each active context consumes two file descriptors.

    By default (`always_clean=False`), the file itself is retained on exception for
    debugging; pass `always_clean=True` to delete it unconditionally.

    Usage:
      with temp_output_file() as (fd, path):
        ...
    """
    if dir and make_parents:
        Path(dir).mkdir(parents=True, exist_ok=True)

    fd, path = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=str(dir) if dir else None)
    probe_fd: int | None = None
    try:
        orig_stat = os.fstat(fd)
        if os.name == "posix" and _fcntl is not None:
            probe_fd = os.dup(fd)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        rmtree_or_file(path, ignore_errors=True)
        raise
    result = (fd, Path(path))
    exited_cleanly = False

    try:
        yield result
        exited_cleanly = True
    finally:
        # Always close fd so exceptions don't leak OS file descriptors, while verifying it
        # still refers to our original Open File Description so a reused fd is never closed.
        try:
            if _is_same_open_file_description(probe_fd, fd, orig_stat):
                os.close(fd)
        except OSError:
            pass
        finally:
            if probe_fd is not None:
                try:
                    os.close(probe_fd)
                except OSError:
                    pass
        if exited_cleanly or always_clean:
            rmtree_or_file(result[1], ignore_errors=True)


@contextmanager
def temp_output_dir(
    prefix: str = "tmp",
    suffix: str = "",
    dir: str | Path | None = None,
    make_parents: bool = False,
    always_clean: bool = False,
) -> Generator[Path, None, None]:
    """
    A context manager for creating a temporary directory deleted on normal exit.

    By default (`always_clean=False`), the directory is retained on exception for
    debugging; pass `always_clean=True` to delete it unconditionally.

    Usage:
      with temp_output_dir() as dirname:
        ...
    """
    if dir and make_parents:
        Path(dir).mkdir(parents=True, exist_ok=True)

    path = tempfile.mkdtemp(prefix=prefix, suffix=suffix, dir=str(dir) if dir else None)
    result = Path(path)
    exited_cleanly = False

    try:
        yield result
        exited_cleanly = True
    finally:
        if exited_cleanly or always_clean:
            rmtree_or_file(result, ignore_errors=True)


def copyfile_atomic(
    source_path: str | Path,
    dest_path: str | Path,
    make_parents: bool = False,
    backup_suffix: str | None = None,
    force: bool = False,
    preserve_mode: bool = False,
) -> None:
    """
    Copy a file on the local filesystem atomically so partial copies never appear at `dest_path`.
    Preserves nanosecond access/modification timestamps. On POSIX, by default
    (`preserve_mode=False`), stages the file with the source mode masked by the process umask
    so restrictive umasks and private source permissions are respected; pass `preserve_mode=True`
    to replicate source permission bits and extended attributes (including POSIX ACLs where
    supported) verbatim.
    """
    source_path = Path(source_path)
    dest_path = Path(dest_path)
    with atomic_output_file(
        dest_path, make_parents=make_parents, backup_suffix=backup_suffix, force=force
    ) as tmp_path:
        _copy_file_to_staged(source_path, tmp_path, preserve_mode=preserve_mode)


def copytree_atomic(
    source_path: str | Path,
    dest_path: str | Path,
    make_parents: bool = False,
    backup_suffix: str | None = None,
    symlinks: bool = False,
    force: bool = False,
) -> None:
    """
    Copy a file, symlink, or directory recursively and atomically, renaming the file or
    top-level directory into place when complete. Unlike `shutil.copytree`, this works on
    files and symlinks as well as directories.
    """
    source_path = Path(source_path)
    dest_path = Path(dest_path)
    with atomic_output_file(
        dest_path, make_parents=make_parents, backup_suffix=backup_suffix, force=force
    ) as tmp_path:
        _stage_copy(source_path, tmp_path, symlinks=symlinks)


def rmtree_or_file(path: str | Path, ignore_errors: bool = False) -> None:
    """
    Remove a file, symlink (including broken symlinks), Windows junction, or directory tree.
    Unlike `shutil.rmtree`, this works on files, symlinks, and junctions as well as directories.
    """
    if ignore_errors and not os.path.lexists(path):
        return
    if os.path.isdir(path) and not os.path.islink(path) and not _is_junction(path):
        shutil.rmtree(path, ignore_errors=ignore_errors)
    else:
        try:
            os.unlink(path)
        except OSError:
            if not ignore_errors:
                raise


def chmod_native(path: str | Path, mode_expression: str, recursive: bool = False) -> None:
    """
    Invoke native POSIX `chmod` for fast recursive changes and symbolic expressions such as `+X`.
    Raises `NotImplementedError` on non-POSIX platforms.
    """
    if os.name != "posix":
        raise NotImplementedError("chmod_native is only supported on POSIX platforms")
    path = Path(path)
    popenargs = ["chmod"]
    if recursive:
        popenargs.append("-R")
    # Terminate option parsing so leading-dash mode expressions (e.g. "-x") or filenames
    # cannot be interpreted as CLI flags.
    popenargs.extend(["--", mode_expression, str(path)])
    subprocess.check_call(popenargs)


# Strings


def lenb(s: str, encoding: str = "utf-8") -> int:
    """
    Convenience for length of a string in bytes.
    """
    return len(s.encode(encoding))


def ensure_str(
    s: str | bytes | bytearray | memoryview,
    encoding: str = "utf-8",
    errors: str = "strict",
) -> str:
    """
    Ensure the input is a `str`. Decodes `bytes`, `bytearray`, or `memoryview` using
    `encoding` and `errors`; returns an existing `str` unchanged without re-encoding.
    Raises `TypeError` for unsupported types.
    """
    if isinstance(s, str):
        return s
    if isinstance(s, (bytes, bytearray)):
        return s.decode(encoding, errors)
    if isinstance(s, memoryview):  # pyright: ignore[reportUnnecessaryIsInstance] # Runtime guard for untyped callers.
        return s.tobytes().decode(encoding, errors)
    raise TypeError(  # pyright: ignore[reportUnreachable] # Runtime guard for untyped callers.
        f"Expected str, bytes, bytearray, or memoryview, got {type(s).__name__}"
    )


def ensure_bytes(
    s: str | bytes | bytearray | memoryview,
    encoding: str = "utf-8",
    errors: str = "strict",
) -> bytes:
    """
    Ensure the input is immutable `bytes`. Encodes `str` using `encoding` and `errors`,
    copies `bytearray` or `memoryview` to `bytes`, and returns an existing `bytes` object
    unchanged without re-encoding. Raises `TypeError` for unsupported types.
    """
    if isinstance(s, bytes):
        return s
    if isinstance(s, (bytearray, memoryview)):
        return bytes(s)
    if isinstance(s, str):  # pyright: ignore[reportUnnecessaryIsInstance] # Runtime guard for untyped callers.
        return s.encode(encoding, errors)
    raise TypeError(  # pyright: ignore[reportUnreachable] # Runtime guard for untyped callers.
        f"Expected str, bytes, bytearray, or memoryview, got {type(s).__name__}"
    )
