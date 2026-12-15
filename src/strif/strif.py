"""
Strif is a tiny (~1000 loc) library of string and file utilities
for Python 3.11+.

More information: https://github.com/jlevy/strif
"""

import atexit
import base64
import ctypes
import errno
import hashlib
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
from collections.abc import Callable, Generator, Sequence, Sized
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

_fcntl: Any
if sys.platform != "win32":
    import fcntl as _fcntl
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
_NON_ALPHANUM_CHARS = re.compile(r"[^a-z0-9]+", re.IGNORECASE)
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
    (
        errno.EPERM,
        errno.EACCES,
        errno.ENOTSUP,
        getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
        errno.EMLINK,
        getattr(errno, "ENOSYS", errno.ENOTSUP),
    )
)
_LINK_UNSUPPORTED_WINERRORS = frozenset((1, 50))  # ERROR_INVALID_FUNCTION, ERROR_NOT_SUPPORTED
_NOREPLACE_UNSUPPORTED_ERRNOS = frozenset(
    (
        errno.ENOTSUP,
        getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
        getattr(errno, "ENOSYS", errno.ENOTSUP),
        errno.EINVAL,
    )
)
_NO_CLOBBER_COLLISION_ERRNOS = frozenset(
    (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR, errno.EACCES)
)
_DARWIN_AT_FDCWD = -2
_DARWIN_RENAME_EXCL = 4
_LINUX_AT_FDCWD = -100
_LINUX_RENAME_NOREPLACE = 1


def _validate_no_nul(path: str | Path, param_name: str = "path") -> None:
    if "\x00" in os.fspath(path):
        raise ValueError(f"Invalid {param_name} (embedded null byte)")


def _is_link_unsupported_error(e: OSError) -> bool:
    return (
        e.errno in _LINK_UNSUPPORTED_ERRNOS
        or getattr(e, "winerror", None) in _LINK_UNSUPPORTED_WINERRORS
    )


def _is_noreplace_unsupported_error(e: OSError) -> bool:
    return e.errno in _NOREPLACE_UNSUPPORTED_ERRNOS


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

    libc = ctypes.CDLL(None, use_errno=True)
    rename_fn: Any
    if sys.platform == "darwin":
        rename_fn = getattr(libc, "renameatx_np", None)
        at_fdcwd = _DARWIN_AT_FDCWD
        flags = _DARWIN_RENAME_EXCL
    elif sys.platform.startswith("linux"):
        rename_fn = getattr(libc, "renameat2", None)
        at_fdcwd = _LINUX_AT_FDCWD
        flags = _LINUX_RENAME_NOREPLACE
    else:
        rename_fn = None
        at_fdcwd = 0
        flags = 0

    if rename_fn is None:
        raise OSError(
            errno.ENOTSUP,
            "Atomic no-replace rename is not supported on this platform",
            str(dest),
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
    rc: int = rename_fn(at_fdcwd, src_bytes, at_fdcwd, dest_bytes, flags)
    if rc == 0:
        return

    err = ctypes.get_errno()
    if err == errno.EEXIST or (
        err in (errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR) and os.path.lexists(dest)
    ):
        raise FileExistsError(err, os.strerror(err), str(dest))
    raise OSError(err, os.strerror(err), str(src), None, str(dest))


def _rename_noreplace_nt(src: Path, dest: Path) -> None:
    """
    Atomically rename `src` to `dest` on Windows, where `os.rename()` is natively
    non-replacing (raising `FileExistsError` if `dest` exists).
    """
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


def _restore_no_clobber(src: Path, dest: Path) -> bool:
    """
    Move private recovery/claimed path `src` back to `dest` only if `dest` does not exist.
    Returns `True` on success, `False` if `dest` is already occupied (leaving `src` intact),
    and raises `OSError` on unexpected failures.
    """
    if os.name == "nt":
        try:
            _rename_noreplace_nt(src, dest)
            return True
        except FileExistsError:
            return False

    try:
        _rename_noreplace_posix(src, dest)
        return True
    except FileExistsError:
        return False
    except OSError as e:
        if not _is_noreplace_unsupported_error(e):
            raise
        src_stat = os.lstat(src)
        if stat.S_ISREG(src_stat.st_mode):
            try:
                os.link(src, dest)
            except FileExistsError:
                return False
            try:
                os.unlink(src)
            except FileNotFoundError:
                pass
            return True
        if stat.S_ISLNK(src_stat.st_mode):
            try:
                os.symlink(os.readlink(src), dest, target_is_directory=src.is_dir())
            except FileExistsError:
                return False
            try:
                os.unlink(src)
            except FileNotFoundError:
                pass
            return True
        raise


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


def _is_real_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _same_inode(a_stat: os.stat_result, path: Path) -> bool:
    try:
        return os.path.samestat(a_stat, os.lstat(path))
    except OSError:
        return False


def _same_parent_dir(a: Path, b: Path) -> bool:
    if a.parent.resolve() == b.parent.resolve():
        return True
    try:
        return os.path.samestat(os.stat(a.parent), os.stat(b.parent))
    except OSError:
        return False


def _same_source_identity(orig_stat: os.stat_result, cur_stat: os.stat_result) -> bool:
    return os.path.samestat(orig_stat, cur_stat) and stat.S_IFMT(cur_stat.st_mode) == stat.S_IFMT(
        orig_stat.st_mode
    )


def _format_recovery_paths(*paths: Path | None) -> str:
    surviving = [quote_if_needed(p) for p in paths if p is not None and os.path.lexists(p)]
    if not surviving:
        return ""
    return f"; surviving recovery paths: {', '.join(surviving)}"


def _displace_path(dest: Path) -> Path:
    displaced = dest.with_name(f".{dest.name}.{new_uid()}.old")
    os.replace(dest, displaced)
    return displaced


def _claim_and_unlink_entry(path: Path, expected_stat: os.stat_result) -> bool:
    """
    Unlink non-directory `path` only if it still refers to the exact entry in `expected_stat`.
    Claims `path` to a private sibling name before verifying identity so a concurrent
    replacement at `path` is never deleted.

    Returns `True` if the expected entry was removed (or already absent), `False` if a
    concurrent replacement was detected and safely restored to `path`. Raises `OSError` if
    unlinking fails or if a displaced concurrent replacement cannot be restored (preserving it
    at the claimed sibling path).
    """
    claimed = path.with_name(f".{path.name}.{new_uid()}.rm")
    try:
        os.rename(path, claimed)
    except FileNotFoundError:
        return True

    try:
        claimed_stat = os.lstat(claimed)
    except FileNotFoundError:
        return True

    if _same_source_identity(expected_stat, claimed_stat):
        try:
            os.unlink(claimed)
        except FileNotFoundError:
            return True
        except BaseException:
            # Best-effort restore so a failed unlink does not strand the entry under a hidden name.
            try:
                _restore_no_clobber(claimed, path)
            except OSError:
                pass
            raise
        return True

    # Another writer replaced `path` right before our rename; restore without clobbering.
    try:
        restored = _restore_no_clobber(claimed, path)
    except OSError as restore_err:
        raise OSError(
            restore_err.errno,
            f"Path {quote_if_needed(path)} was replaced concurrently and could not be restored; "
            f"preserved displaced entry at {quote_if_needed(claimed)}",
            str(claimed),
        ) from restore_err
    if not restored:
        raise OSError(
            errno.EEXIST,
            f"Path {quote_if_needed(path)} was replaced concurrently; preserved displaced entry at "
            f"{quote_if_needed(claimed)}",
            str(claimed),
        )
    return False


def _restore_displaced(
    displaced: Path | None,
    dest: Path,
    orig_err: BaseException | None = None,
) -> None:
    if displaced is None:
        return
    try:
        restored = _restore_no_clobber(displaced, dest)
    except OSError as rollback_err:
        note = _format_recovery_paths(displaced, dest)
        if orig_err is not None:
            raise OSError(
                rollback_err.errno,
                f"Rollback failed after error ({orig_err}): {rollback_err}{note}",
                str(dest),
            ) from orig_err
        raise OSError(
            rollback_err.errno,
            f"Rollback failed: {rollback_err}{note}",
            str(dest),
        ) from rollback_err
    if not restored:
        note = _format_recovery_paths(displaced, dest)
        if orig_err is not None:
            raise OSError(
                errno.EEXIST,
                f"Move failed ({orig_err}); {quote_if_needed(dest)} was occupied during rollback, "
                f"prior entry preserved at {quote_if_needed(displaced)}{note}",
                str(dest),
            ) from orig_err
        raise OSError(
            errno.EEXIST,
            f"Rollback could not restore {quote_if_needed(dest)} because path is occupied, "
            f"prior entry preserved at {quote_if_needed(displaced)}{note}",
            str(dest),
        )


def _rollback_hardlinked_backup(
    backup_path: Path,
    installed_stat: os.stat_result,
    displaced_backup: Path | None,
    orig_err: BaseException,
) -> None:
    try:
        removed = _claim_and_unlink_entry(backup_path, installed_stat)
    except OSError as rollback_err:
        err_path = (
            Path(rollback_err.filename) if isinstance(rollback_err.filename, (str, Path)) else None
        )
        note = _format_recovery_paths(err_path, backup_path, displaced_backup)
        raise OSError(
            rollback_err.errno,
            f"Rollback failed after error ({orig_err}): {rollback_err}{note}",
            str(backup_path),
        ) from orig_err

    if not removed:
        note = _format_recovery_paths(displaced_backup)
        prior_msg = (
            f", prior backup preserved at {quote_if_needed(displaced_backup)}"
            if displaced_backup is not None and os.path.lexists(displaced_backup)
            else ""
        )
        raise OSError(
            errno.EEXIST,
            f"Move failed ({orig_err}); concurrent replacement at "
            f"{quote_if_needed(backup_path)} was preserved{prior_msg}{note}",
            str(backup_path),
        ) from orig_err

    _restore_displaced(displaced_backup, backup_path, orig_err)


def _rollback_moved_backup(
    dest: Path,
    backup_path: Path,
    installed_stat: os.stat_result,
    displaced_backup: Path | None,
    orig_err: BaseException,
) -> None:
    claimed_bak = backup_path.with_name(f".{backup_path.name}.{new_uid()}.rm")
    try:
        os.rename(backup_path, claimed_bak)
    except FileNotFoundError:
        note = _format_recovery_paths(displaced_backup)
        raise OSError(
            errno.ENOENT,
            f"Rollback could not restore {quote_if_needed(dest)} after error ({orig_err}): "
            f"backup {quote_if_needed(backup_path)} is missing{note}",
            str(dest),
        ) from orig_err
    except OSError as rollback_err:
        note = _format_recovery_paths(backup_path, displaced_backup)
        raise OSError(
            rollback_err.errno,
            f"Rollback failed after error ({orig_err}): {rollback_err}{note}",
            str(dest),
        ) from orig_err

    try:
        claimed_stat = os.lstat(claimed_bak)
    except FileNotFoundError:
        note = _format_recovery_paths(displaced_backup)
        raise OSError(
            errno.ENOENT,
            f"Rollback could not restore {quote_if_needed(dest)} after error ({orig_err}): "
            f"backup {quote_if_needed(backup_path)} disappeared{note}",
            str(dest),
        ) from orig_err

    if not _same_source_identity(installed_stat, claimed_stat):
        # Another writer replaced backup_path before rollback; restore their entry without clobbering.
        try:
            restored_concurrent = _restore_no_clobber(claimed_bak, backup_path)
        except OSError as restore_err:
            note = _format_recovery_paths(claimed_bak, displaced_backup)
            raise OSError(
                restore_err.errno,
                f"Move failed ({orig_err}); concurrent replacement at "
                f"{quote_if_needed(backup_path)} could not be restored{note}",
                str(claimed_bak),
            ) from orig_err
        if not restored_concurrent:
            note = _format_recovery_paths(claimed_bak, displaced_backup)
            raise OSError(
                errno.EEXIST,
                f"Move failed ({orig_err}); concurrent replacement at "
                f"{quote_if_needed(backup_path)} was preserved at "
                f"{quote_if_needed(claimed_bak)}{note}",
                str(claimed_bak),
            ) from orig_err
        note = _format_recovery_paths(displaced_backup)
        prior_msg = (
            f", prior backup preserved at {quote_if_needed(displaced_backup)}"
            if displaced_backup is not None and os.path.lexists(displaced_backup)
            else ""
        )
        raise OSError(
            errno.EEXIST,
            f"Move failed ({orig_err}); concurrent replacement at "
            f"{quote_if_needed(backup_path)} was preserved and {quote_if_needed(dest)} "
            f"could not be restored{prior_msg}{note}",
            str(backup_path),
        ) from orig_err

    try:
        restored_dest = _restore_no_clobber(claimed_bak, dest)
    except OSError as rollback_err:
        try:
            _restore_no_clobber(claimed_bak, backup_path)
        except OSError:
            pass
        note = _format_recovery_paths(claimed_bak, backup_path, displaced_backup)
        raise OSError(
            rollback_err.errno,
            f"Rollback failed after error ({orig_err}): {rollback_err}{note}",
            str(dest),
        ) from orig_err

    if not restored_dest:
        try:
            _restore_no_clobber(claimed_bak, backup_path)
        except OSError:
            pass
        note = _format_recovery_paths(claimed_bak, backup_path, displaced_backup)
        raise OSError(
            errno.EEXIST,
            f"Rollback could not restore {quote_if_needed(dest)} after error "
            f"({orig_err}) because destination is occupied{note}",
            str(dest),
        ) from orig_err

    _restore_displaced(displaced_backup, backup_path, orig_err)


def _replace_with_recovery(staged: Path, dest: Path, *, allow_dir_replace: bool) -> None:
    """
    Replace `dest` with `staged`, displacing `dest` to a recoverable sibling path whenever
    `Path.replace()` cannot directly overwrite `dest` (either side is a non-symlink directory
    and `dest` exists). Restores `dest` if `Path.replace()` fails, and removes the displaced
    target only after commit succeeds.
    """
    dest_is_dir = _is_real_dir(dest)
    staged_is_dir = _is_real_dir(staged)

    if dest_is_dir and not allow_dir_replace:
        raise FileExistsError(f"Destination is a directory: {quote_if_needed(dest)}")
    if staged_is_dir and not dest_is_dir and os.path.lexists(dest) and not allow_dir_replace:
        raise FileExistsError(f"Destination exists and is not a directory: {quote_if_needed(dest)}")

    needs_displacement = dest_is_dir or (staged_is_dir and os.path.lexists(dest))
    displaced: Path | None = None
    if needs_displacement:
        try:
            displaced = _displace_path(dest)
        except FileNotFoundError:
            displaced = None

    try:
        staged.replace(dest)
    except BaseException as err:
        _restore_displaced(displaced, dest, err)
        raise

    if displaced is not None:
        rmtree_or_file(displaced, ignore_errors=True)


def _commit_with_backup(
    staged: Path,
    dest: Path,
    backup_path: Path | None,
    *,
    allow_dir_replace: bool,
) -> None:
    """
    Commit `staged` to `dest`, optionally moving an existing `dest` to `backup_path`.
    Restores both `dest` and any pre-existing `backup_path` if commit fails.
    """
    if backup_path is None:
        _replace_with_recovery(staged, dest, allow_dir_replace=allow_dir_replace)
        return

    displaced_backup: Path | None = None
    moved_backup_stat: os.stat_result | None = None
    try:
        dest_stat: os.stat_result | None = os.lstat(dest)
    except FileNotFoundError:
        dest_stat = None

    if dest_stat is not None:
        if os.path.lexists(backup_path):
            try:
                displaced_backup = _displace_path(backup_path)
            except FileNotFoundError:
                displaced_backup = None
        try:
            dest.replace(backup_path)
            moved_backup_stat = dest_stat
        except FileNotFoundError:
            _restore_displaced(displaced_backup, backup_path)
            displaced_backup = None
        except BaseException as err:
            _restore_displaced(displaced_backup, backup_path, err)
            raise

    try:
        _replace_with_recovery(staged, dest, allow_dir_replace=allow_dir_replace)
    except BaseException as err:
        if moved_backup_stat is not None:
            _rollback_moved_backup(dest, backup_path, moved_backup_stat, displaced_backup, err)
        raise

    if displaced_backup is not None:
        rmtree_or_file(displaced_backup, ignore_errors=True)


def _has_ancestor_with_stat(path: Path, target_stat: os.stat_result) -> bool:
    for candidate in (path, *path.parents):
        try:
            if os.path.samestat(target_stat, os.stat(candidate)):
                return True
        except OSError:
            continue
    return False


def _paths_overlap(src_path: Path, backup_path: Path, src_stat: os.stat_result) -> bool:
    if _same_parent_dir(src_path, backup_path):
        if src_path.name == backup_path.name:
            return True
        if os.path.lexists(backup_path):
            try:
                bak_stat = os.lstat(backup_path)
            except OSError:
                bak_stat = None
            if (
                bak_stat is not None
                and os.path.samestat(src_stat, bak_stat)
                and (
                    src_path.name.casefold() == backup_path.name.casefold()
                    or src_stat.st_nlink == 1
                )
            ):
                return True

    src_parent_res = src_path.parent.resolve(strict=False)
    bak_parent_res = backup_path.parent.resolve(strict=False)
    bak_canonical = bak_parent_res / backup_path.name

    # Reject when backup_path is an ancestor directory of src_path (including symlink aliases).
    bak_dirs: list[Path] = [bak_canonical]
    bak_dir_stat: os.stat_result | None = None
    if backup_path.is_dir():
        bak_dirs.append(backup_path.resolve(strict=False))
        try:
            bak_dir_stat = os.stat(backup_path)
        except OSError:
            bak_dir_stat = None

    for bak_dir in bak_dirs:
        if src_parent_res == bak_dir or src_parent_res.is_relative_to(bak_dir):
            return True
    if bak_dir_stat is not None and _has_ancestor_with_stat(src_parent_res, bak_dir_stat):
        return True

    # Reject when src_path (a real directory) is an ancestor of backup_path.
    if stat.S_ISDIR(src_stat.st_mode):
        src_res = src_path.resolve(strict=False)
        if bak_parent_res == src_res or bak_parent_res.is_relative_to(src_res):
            return True
        if _has_ancestor_with_stat(bak_parent_res, src_stat):
            return True

    return False


def _publish_no_clobber(src: Path, dest: Path, *, is_staged: bool = False) -> None:
    """
    Publish `src` to `dest` without overwriting any existing or concurrently created target.
    Raises `FileExistsError` on collision while leaving both `src` and `dest` intact.
    Tries a single atomic no-replace rename first; on POSIX filesystems lacking
    `RENAME_NOREPLACE`/`RENAME_EXCL` (`ENOTSUP`/`ENOSYS`/`EINVAL`), falls back to `os.link()`
    or `os.symlink()` followed by verified source cleanup (never unlinking `dest` on failure).
    """
    if os.name == "nt":
        _rename_noreplace_nt(src, dest)
        return

    try:
        _rename_noreplace_posix(src, dest)
        return
    except FileExistsError:
        raise
    except OSError as e:
        if not _is_noreplace_unsupported_error(e):
            raise
        fallback_err = e

    src_stat = os.lstat(src)
    if stat.S_ISREG(src_stat.st_mode):
        os.link(src, dest)
    elif stat.S_ISLNK(src_stat.st_mode):
        os.symlink(os.readlink(src), dest, target_is_directory=src.is_dir())
    else:
        raise fallback_err

    if is_staged:
        os.unlink(src)
        return

    if not _claim_and_unlink_entry(src, src_stat):
        stale_errno: int = getattr(errno, "ESTALE", errno.EINVAL)
        raise OSError(
            stale_errno,
            f"Source changed during move; preserved replacement at {quote_if_needed(src)}",
            str(src),
        )


def _move_same_inode_with_backup(
    src_path: Path,
    dest_path: Path,
    src_stat: os.stat_result,
    dest_stat: os.stat_result,
    backup_path: Path,
) -> None:
    """
    Complete `move_file()` when `src_path` and `dest_path` are distinct hard-link names for
    the same inode (where POSIX `rename()` would be a no-op). Prepares `backup_path` before
    unlinking `src_path`.
    """
    if _same_inode(dest_stat, backup_path):
        if not _claim_and_unlink_entry(src_path, src_stat):
            stale_errno: int = getattr(errno, "ESTALE", errno.EINVAL)
            raise OSError(
                stale_errno,
                f"Source changed during move; preserved replacement at {quote_if_needed(src_path)}",
                str(src_path),
            )
        return

    bak_tmp = dest_path.with_name(f".{dest_path.name}.{new_uid()}.bak_tmp")
    if stat.S_ISREG(dest_stat.st_mode):
        try:
            os.link(dest_path, bak_tmp)
        except OSError as e:
            if not _is_link_unsupported_error(e):
                raise
            try:
                _stage_copy(dest_path, bak_tmp, symlinks=True, preserve_mode=True)
            except BaseException:
                rmtree_or_file(bak_tmp, ignore_errors=True)
                raise
    else:
        try:
            _stage_copy(dest_path, bak_tmp, symlinks=True, preserve_mode=True)
        except BaseException:
            rmtree_or_file(bak_tmp, ignore_errors=True)
            raise

    displaced_backup: Path | None = None
    if os.path.lexists(backup_path):
        try:
            displaced_backup = _displace_path(backup_path)
        except FileNotFoundError:
            displaced_backup = None
        except BaseException:
            rmtree_or_file(bak_tmp, ignore_errors=True)
            raise

    try:
        installed_stat = os.lstat(bak_tmp)
        bak_tmp.replace(backup_path)
    except BaseException as err:
        rmtree_or_file(bak_tmp, ignore_errors=True)
        _restore_displaced(displaced_backup, backup_path, err)
        raise

    try:
        removed = _claim_and_unlink_entry(src_path, src_stat)
    except BaseException as err:
        _rollback_hardlinked_backup(backup_path, installed_stat, displaced_backup, err)
        raise
    if not removed:
        stale_errno = getattr(errno, "ESTALE", errno.EINVAL)
        stale_err = OSError(
            stale_errno,
            f"Source changed during move; preserved replacement at {quote_if_needed(src_path)}",
            str(src_path),
        )
        _rollback_hardlinked_backup(backup_path, installed_stat, displaced_backup, stale_err)
        raise stale_err

    if displaced_backup is not None:
        rmtree_or_file(displaced_backup, ignore_errors=True)


def _move_file_same_device(
    src_path: Path,
    dest_path: Path,
    *,
    src_stat: os.stat_result,
    backup_path: Path | None,
) -> None:
    if backup_path is None:
        _publish_no_clobber(src_path, dest_path, is_staged=False)
        return

    try:
        dest_stat = os.lstat(dest_path)
    except FileNotFoundError:
        os.replace(src_path, dest_path)
        return

    # Case 1: Regular file dest_path and non-dir src_path. Keep dest_path continuously live
    # by committing the hardlinked backup BEFORE replacing dest_path with src_path.
    if stat.S_ISREG(dest_stat.st_mode) and not stat.S_ISDIR(src_stat.st_mode):
        if _same_inode(dest_stat, backup_path):
            # backup_path already links dest_path's inode; replace dest_path directly.
            os.replace(src_path, dest_path)
            return

        bak_tmp = dest_path.with_name(f".{dest_path.name}.{new_uid()}.bak_tmp")
        try:
            os.link(dest_path, bak_tmp)
        except FileNotFoundError:
            os.replace(src_path, dest_path)
            return
        except OSError as e:
            if not _is_link_unsupported_error(e):
                raise
        else:
            displaced_backup: Path | None = None
            if os.path.lexists(backup_path):
                try:
                    displaced_backup = _displace_path(backup_path)
                except FileNotFoundError:
                    displaced_backup = None
                except BaseException:
                    rmtree_or_file(bak_tmp, ignore_errors=True)
                    raise

            try:
                installed_stat = os.lstat(bak_tmp)
                bak_tmp.replace(backup_path)
            except BaseException as err:
                rmtree_or_file(bak_tmp, ignore_errors=True)
                _restore_displaced(displaced_backup, backup_path, err)
                raise

            try:
                os.replace(src_path, dest_path)
            except BaseException as err:
                _rollback_hardlinked_backup(backup_path, installed_stat, displaced_backup, err)
                raise

            if displaced_backup is not None:
                rmtree_or_file(displaced_backup, ignore_errors=True)
            return

    # Case 2: Non-regular dest_path, directory src_path, or hardlinks unsupported.
    # Commit dest_path -> backup_path BEFORE touching src_path so any backup failure leaves
    # src_path, dest_path, and any prior backup_path intact at their original paths.
    displaced_backup = None
    if os.path.lexists(backup_path):
        try:
            displaced_backup = _displace_path(backup_path)
        except FileNotFoundError:
            displaced_backup = None

    try:
        dest_path.replace(backup_path)
    except FileNotFoundError:
        _restore_displaced(displaced_backup, backup_path)
        os.replace(src_path, dest_path)
        return
    except BaseException as err:
        _restore_displaced(displaced_backup, backup_path, err)
        raise

    try:
        os.replace(src_path, dest_path)
    except BaseException as err:
        _rollback_moved_backup(dest_path, backup_path, dest_stat, displaced_backup, err)
        raise

    if displaced_backup is not None:
        rmtree_or_file(displaced_backup, ignore_errors=True)


def _stage_dir_with_manifest(
    src_dir: Path, staged_dir: Path
) -> tuple[list[tuple[Path, os.stat_result]], list[tuple[Path, os.stat_result]]]:
    """
    Recursively stage directory `src_dir` into `staged_dir` without following symlinks,
    recording `(src_path, os.lstat)` manifests for every copied leaf and subdirectory.
    `copied_dirs` is ordered top-down (including `src_dir`) so `reversed(copied_dirs)` is
    strictly bottom-up for verified `os.rmdir()` cleanup.
    """
    copied_leaves: list[tuple[Path, os.stat_result]] = []
    copied_dirs: list[tuple[Path, os.stat_result]] = []
    staged_dirs_meta: list[tuple[Path, os.stat_result]] = []

    def _copy_dir(cur_src: Path, cur_dst: Path, dir_stat: os.stat_result) -> None:
        cur_dst.mkdir(mode=0o700 if os.name == "posix" else 0o777)
        copied_dirs.append((cur_src, dir_stat))
        staged_dirs_meta.append((cur_dst, dir_stat))

        with os.scandir(cur_src) as it:
            entries = sorted(it, key=lambda e: e.name)

        for entry in entries:
            src_entry = cur_src / entry.name
            dst_entry = cur_dst / entry.name
            entry_stat = os.lstat(src_entry)
            if stat.S_ISLNK(entry_stat.st_mode):
                os.symlink(
                    os.readlink(src_entry),
                    dst_entry,
                    target_is_directory=src_entry.is_dir(),
                )
                if os.utime in os.supports_follow_symlinks:
                    try:
                        os.utime(
                            dst_entry,
                            ns=(entry_stat.st_atime_ns, entry_stat.st_mtime_ns),
                            follow_symlinks=False,
                        )
                    except OSError:
                        pass
                copied_leaves.append((src_entry, entry_stat))
            elif stat.S_ISDIR(entry_stat.st_mode):
                _copy_dir(src_entry, dst_entry, entry_stat)
            elif stat.S_ISREG(entry_stat.st_mode):
                copied_stat = _copy_file_to_staged(src_entry, dst_entry, preserve_mode=True)
                copied_leaves.append((src_entry, copied_stat))
            else:
                raise shutil.SpecialFileError(f"`{src_entry}` is a special file")

    root_stat = os.lstat(src_dir)
    if not stat.S_ISDIR(root_stat.st_mode):
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(src_dir))
    _copy_dir(src_dir, staged_dir, root_stat)

    # Restore directory timestamps and permissions bottom-up after all children are staged.
    for dst_subdir, dir_stat in reversed(staged_dirs_meta):
        os.utime(dst_subdir, ns=(dir_stat.st_atime_ns, dir_stat.st_mtime_ns))
        os.chmod(dst_subdir, stat.S_IMODE(dir_stat.st_mode))

    return copied_leaves, copied_dirs


def _remove_copied_dir_entries(
    src_dir: Path,
    copied_leaves: list[tuple[Path, os.stat_result]],
    copied_dirs: list[tuple[Path, os.stat_result]],
) -> None:
    """
    Remove only the exact files, symlinks, and empty directories captured in the copy
    manifest. Preserves any concurrently added or replaced entries and raises `OSError`
    when the source tree changed.
    """
    valid_dirs: set[Path] = set()
    missing_dirs: set[Path] = set()
    changed = False
    first_err: OSError | None = None

    for dir_path, dir_stat in copied_dirs:
        if dir_path != src_dir:
            if dir_path.parent in missing_dirs:
                missing_dirs.add(dir_path)
                continue
            if dir_path.parent not in valid_dirs:
                changed = True
                continue
        try:
            cur_stat = os.lstat(dir_path)
        except FileNotFoundError:
            missing_dirs.add(dir_path)
            continue
        if _same_source_identity(dir_stat, cur_stat):
            valid_dirs.add(dir_path)
        else:
            changed = True

    for leaf_path, leaf_stat in copied_leaves:
        if leaf_path.parent not in valid_dirs:
            continue
        try:
            if not _claim_and_unlink_entry(leaf_path, leaf_stat):
                changed = True
        except OSError as err:
            if first_err is None:
                first_err = err
            changed = True

    for dir_path, dir_stat in reversed(copied_dirs):
        if dir_path not in valid_dirs:
            continue
        try:
            cur_stat = os.lstat(dir_path)
        except FileNotFoundError:
            continue
        if not _same_source_identity(dir_stat, cur_stat):
            changed = True
            continue
        try:
            os.rmdir(dir_path)
        except FileNotFoundError:
            continue
        except OSError as err:
            if err.errno in (errno.ENOTEMPTY, errno.EEXIST):
                changed = True
            else:
                if first_err is None:
                    first_err = err
                changed = True

    if first_err is not None:
        raise first_err
    if changed:
        raise OSError(
            errno.ENOTEMPTY,
            f"Source changed during cross-device move; preserved new or modified entries under "
            f"{quote_if_needed(src_dir)}",
            str(src_dir),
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
    existing backup if the copy fails. Returns the created backup `Path` or `None`.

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
    copytree_atomic(path, backup_path, symlinks=symlinks, force=True)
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

    Validates that `src_path` exists and does not overlap `backup_path` before mutating
    anything. Same-filesystem moves use atomic link/rename operations; cross-device moves
    (`EXDEV`) stage completely in the destination directory while keeping `dest_path` live,
    then commit atomically before removing `src_path`. When `keep_backup=False`, refuses to
    clobber an existing or concurrently created `dest_path`.
    """
    _validate_no_nul(src_path, "src_path")
    _validate_no_nul(dest_path, "dest_path")
    src_path = Path(src_path)
    dest_path = Path(dest_path)

    if not os.path.lexists(src_path):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(src_path))
    if dest_path.name in ("", ".", ".."):
        raise ValueError(f"Invalid destination path: {quote_if_needed(dest_path)}")

    src_stat = os.lstat(src_path)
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
                # On case-insensitive filesystems (macOS APFS/HFS+, Windows NTFS), foo.txt -> FOO.txt
                # resolves to the same directory entry and must rename in place without backing up src.
                if os.path.samestat(src_stat, dest_stat) and (
                    src_path.name.casefold() == dest_path.name.casefold() or src_stat.st_nlink == 1
                ):
                    os.replace(src_path, dest_path)
                    return
            if os.path.samestat(src_stat, dest_stat):
                same_inode_dest = True

    if stat.S_ISDIR(src_stat.st_mode):
        src_resolved = src_path.resolve()
        dest_parent_resolved = dest_path.parent.resolve(strict=False)
        if dest_parent_resolved == src_resolved or dest_parent_resolved.is_relative_to(
            src_resolved
        ):
            raise ValueError(
                f"Cannot move directory {quote_if_needed(src_path)} into itself "
                f"({quote_if_needed(dest_path)})"
            )

    backup_path: Path | None = None
    if keep_backup:
        _validate_suffix(backup_suffix, "backup_suffix")
        backup_path = dest_path.with_name(dest_path.name + _expand_backup_suffix(backup_suffix))
        if _paths_overlap(src_path, backup_path, src_stat):
            raise ValueError(
                f"Backup path {quote_if_needed(backup_path)} overlaps source "
                f"{quote_if_needed(src_path)}; pass keep_backup=False or a different backup_suffix"
            )
    elif dest_exists:
        raise FileExistsError(f"Destination file already exists: {quote_if_needed(dest_path)}")

    if same_inode_dest:
        assert backup_path is not None and dest_stat is not None
        _move_same_inode_with_backup(src_path, dest_path, src_stat, dest_stat, backup_path)
        return

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    same_device = src_stat.st_dev == os.stat(dest_path.parent).st_dev

    if same_device:
        try:
            _move_file_same_device(src_path, dest_path, src_stat=src_stat, backup_path=backup_path)
            return
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise

    # Cross-device move: stage completely next to dest_path while keeping dest_path live.
    staged = dest_path.with_name(f"{dest_path.name}{new_uid()}.partial")
    copied_leaves: list[tuple[Path, os.stat_result]] = []
    copied_dirs: list[tuple[Path, os.stat_result]] = []
    copied_leaf_stat = src_stat
    try:
        if stat.S_ISDIR(src_stat.st_mode):
            copied_leaves, copied_dirs = _stage_dir_with_manifest(src_path, staged)
        elif stat.S_ISLNK(src_stat.st_mode):
            os.symlink(os.readlink(src_path), staged, target_is_directory=src_path.is_dir())
        else:
            copied_leaf_stat = _copy_file_to_staged(src_path, staged, preserve_mode=True)
        if backup_path is None:
            _publish_no_clobber(staged, dest_path, is_staged=True)
        else:
            _commit_with_backup(staged, dest_path, backup_path, allow_dir_replace=True)
    except BaseException:
        rmtree_or_file(staged, ignore_errors=True)
        raise

    if stat.S_ISDIR(src_stat.st_mode):
        _remove_copied_dir_entries(src_path, copied_leaves, copied_dirs)
    elif not _claim_and_unlink_entry(src_path, copied_leaf_stat):
        stale_errno: int = getattr(errno, "ESTALE", errno.EINVAL)
        raise OSError(
            stale_errno,
            f"Source changed during cross-device move; preserved replacement at "
            f"{quote_if_needed(src_path)}",
            str(src_path),
        )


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

    tmp_path = dest_path.with_name(dest_path.name + new_uid() + tmp_suffix)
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
    exit (even on exception). On POSIX, exit verifies Open File Description identity so even
    closing `fd` and reopening the same path will not close the caller's new handle; on
    Windows, exit guards against different-file FD reuse via `os.path.samestat()`. Callers
    that need an independently owned handle should open `path` or call `os.dup(fd)`.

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


def _copy_file_to_staged(
    source_path: Path,
    tmp_path: Path,
    *,
    preserve_mode: bool = False,
) -> os.stat_result:
    st = os.stat(source_path)
    if stat.S_ISFIFO(st.st_mode) or stat.S_ISSOCK(st.st_mode):
        raise shutil.SpecialFileError(f"`{source_path}` is a named pipe or socket")
    if tmp_path == Path(os.devnull):
        shutil.copyfile(source_path, tmp_path)
        return st
    if os.name == "posix":
        src_mode = stat.S_IMODE(st.st_mode) & 0o777
        with source_path.open("rb") as src_f:
            st = os.fstat(src_f.fileno())
            if stat.S_ISFIFO(st.st_mode) or stat.S_ISSOCK(st.st_mode):
                raise shutil.SpecialFileError(f"`{source_path}` is a named pipe or socket")
            with _open_for_mode(tmp_path, "wb", src_mode) as dst_f:
                shutil.copyfileobj(src_f, dst_f)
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
    if symlinks and source_path.is_symlink():
        os.symlink(os.readlink(source_path), tmp_path, target_is_directory=source_path.is_dir())
    elif source_path.is_dir():
        shutil.copytree(source_path, tmp_path, symlinks=symlinks)
    else:
        _copy_file_to_staged(source_path, tmp_path, preserve_mode=preserve_mode)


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
    to replicate source permission bits verbatim via `os.chmod()`.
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
    Remove a file, symlink (including broken symlinks), or directory tree.
    Unlike `shutil.rmtree`, this works on files and symlinks as well as directories.
    """
    if ignore_errors and not os.path.lexists(path):
        return
    if os.path.isdir(path) and not os.path.islink(path):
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
