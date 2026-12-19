"""
Zero-dependency cross-platform, NFS- and SMB-safe advisory directory mutex.

Why `mkdir_lock` (and why a `flock`-free lock is often preferable)?
    Even "local" scripts routinely hit NFS home directories, cloud filestores
    (EFS/Filestore), SMB shares, or bind mounts. OS advisory locks
    (`flock`/`fcntl`/`lockf`/`LockFileEx`) do not merely lack support on some
    mounts—they degrade silently, wedge, hang, or drop locks mid-flight:
    `flock(2)` silently falls back to host-local on Linux NFS directory fds,
    `nolock` mounts, and `gcsfuse`; NFSv3 NLM (`lockd`/`statd`) can wedge
    orphaned locks indefinitely after a client crash or hang on blocked RPC
    ports; POSIX `fcntl`/`lockf` is process-scoped so closing *any* fd to the
    same file in another thread drops the process's lock; and `/tmp` cleaners
    can unlink lock files while waiters queue.

    Like Git's `O_CREAT | O_EXCL` `.lock` files, `mkdir_lock` deliberately
    rejects kernel advisory locks in favor of visible, crash-inspectable
    filesystem paths without kernel `lockd` state or age-based breaking. It
    generalizes that philosophy to arbitrary multi-file critical sections:
    transient protocol sidecars live inside one ephemeral sibling directory
    `.<name>.locktmp/` (removed via atomic `os.rmdir()` whenever empty), using
    `strif`-style UTC-timestamped base36 IDs so `ls -la .*.locktmp/` sorts
    chronologically for crash triage. Acquirers stage `stage-<id>/lock_info.json`
    and publish it to `lock_path` in one atomic `os.rename()` syscall; every
    release and dead-owner quarantine coordinates through non-empty
    `stale-<token>` tombstones protected by `guard-<id>` hazard pointers
    (using pure-stdlib `(host, boot_id, pidns, pid, start_ticks/create_time)`
    liveness), removes uncontested tombstones immediately on release, and fails
    closed on live, remote, or ambiguous owners. Pass `reclaim_dead=False` for
    Git-style operator-only mode.

Recommended naming and `.gitignore`:
    Name lock directories `*.lock` (for example `state/index.lock`); their
    ephemeral administration directories match `.*.locktmp/`:

        *.lock/
        .*.locktmp/

Boundaries & preconditions:
    - Exclusive ownership: POSIX `rename(non_empty_dir, empty_dir)` overwrites
      an existing **empty** directory, whereas renaming onto a non-empty
      directory fails atomically with `ENOTEMPTY`/`EEXIST`. This module
      exclusively owns `lock_path`, `<lock_path>/lock_info.json`, and
      `.<name>.locktmp/`; never create a bare empty directory at `lock_path`,
      delete `lock_info.json`, or place unrelated files inside `lock_path` or
      `.<name>.locktmp/`.
    - Minimal filename overhead: `.<name>.locktmp` adds only 9 bytes to
      `lock_path.name` (supporting up to 246-byte basenames on `NAME_MAX=255`),
      and every entry inside `.<name>.locktmp/` has fixed bounded length
      (<= 70 bytes), so any lock basename accepted at acquisition can also be
      released, quarantined, and pruned on every filesystem.
    - Parent directories: `acquire_mkdir_lock()` and `mkdir_lock()` auto-create
      missing parent directories (`mkdir(parents=True, exist_ok=True)`), unlike
      `atomic_output_file()` which defaults to `make_parents=False`.
    - Not for object-store FUSE mounts (`gcsfuse`, `s3fs`), which lack atomic
      directory rename. Use `mkdir_lock` as the default filesystem mutex on
      both local and shared POSIX mounts; for high-frequency single-host
      coordination prefer a single-writer daemon or SQLite, and for object
      storage or high-frequency multi-host writes use a database or
      object-store conditional writes.

Full primary-source research and `strif` Directory Lock Format & Protocol
Specification (`mkdir_lock/v1.0`):
    https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
"""

from __future__ import annotations

import contextlib
import errno
import functools
import json
import logging
import math
import os
import platform
import re
import secrets
import stat
import struct
import sys
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypeVar, cast

__all__ = (
    "DEFAULT_LOCK_TIMEOUT_S",
    "DEFAULT_LOCK_POLL_INTERVAL_S",
    "LOCK_QUARANTINE_RETENTION_S",
    "LOCK_INFO_FILE_NAME",
    "LOCK_FORMAT_VERSION",
    "LockTimeoutError",
    "MkdirLock",
    "acquire_mkdir_lock",
    "release_mkdir_lock",
    "mkdir_lock",
)

log = logging.getLogger(__name__)

DEFAULT_LOCK_TIMEOUT_S = 30.0
"""Default maximum seconds to wait for lock acquisition before raising `LockTimeoutError`."""

DEFAULT_LOCK_POLL_INTERVAL_S = 0.05
"""Default seconds to sleep between contention retries."""

LOCK_QUARANTINE_RETENTION_S = 300.0
"""Minimum seconds to retain quarantined `stale-<token>` tombstones before pruning."""

LOCK_INFO_FILE_NAME = "lock_info.json"
"""Filename of the exclusive JSON lock info record stored inside a held lock directory."""

LOCK_FORMAT_VERSION = "mkdir_lock/v1.0"
"""Self-identifying wire format version for `lock_info.json` and `guard-*` records (Spec v1.0)."""

_LOCK_FORMAT_MAJOR = 1
_LOCK_FORMAT_RE = re.compile(r"^mkdir_lock/v([1-9][0-9]{0,8})\.([0-9]{1,9})$")
_LOCKTMP_SUFFIX = ".locktmp"
_LOCKTMP_RACE_RETRIES = 64
_LOCKTMP_RACE_ERRNOS = frozenset({errno.ENOENT, errno.EINVAL, errno.ESTALE})
_STAGE_REFRESH_INTERVAL_S = LOCK_QUARANTINE_RETENTION_S / 4.0
_CONTENTION_PRUNE_INTERVAL_S = 1.0
_WIN_RETRY_S = 1.0
_WIN_RETRY_POLL_S = 0.01
_MAX_OWNER_BYTES = 65_536

_BASE36_CHARS = "0123456789abcdefghijklmnopqrstuvwxyz"
_TOKEN_RAND_BITS = 96
_GENERATED_TOKEN_PAT = r"[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-z]{1,24}"
_GENERATED_TOKEN_RE = re.compile(rf"^{_GENERATED_TOKEN_PAT}$")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_STAGE_ENTRY_RE = re.compile(rf"^stage-({_GENERATED_TOKEN_PAT})$")
_STALE_ENTRY_RE = re.compile(rf"^stale-({_GENERATED_TOKEN_PAT})$")
_CLEAN_ENTRY_RE = re.compile(rf"^clean-({_GENERATED_TOKEN_PAT})$")
_GUARD_ENTRY_RE = re.compile(rf"^guard-({_GENERATED_TOKEN_PAT})$")
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

_RELEASE_LOCKS_GUARD = threading.Lock()
_RELEASE_LOCKS: dict[str, tuple[threading.Lock, int]] = {}

_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_PINNED_DIR_HANDLES = bool(
    _O_DIRECTORY
    and _O_NOFOLLOW
    and os.open in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
    and os.unlink in os.supports_dir_fd
    and os.rename in os.supports_dir_fd
    and os.listdir in os.supports_fd
)

# Scoped process-liveness constants (Linux / macOS / Windows).
_CREATE_TIME_TOLERANCE_S = 1.0
_BOOT_FALLBACK_TOLERANCE_S = 5
_BOOT_PREFIX = "boot:"
_MAX_POSIX_PID = 0x7FFF_FFFF
_MAX_WIN_PID = 0xFFFF_FFFF

# macOS proc_pidinfo(PROC_PIDTBSDINFO=3) fills a 136-byte struct proc_bsdinfo
# on both arm64 and x86_64: pbi_status @ 4 (uint32, SZOMB=5),
# pbi_start_tvsec @ 120 (uint64), pbi_start_tvusec @ 128 (uint64).
_MACOS_PROC_PIDTBSDINFO = 3
_MACOS_PROC_BSDINFO_SIZE = 136
_MACOS_SZOMB = 5

# Windows OpenProcess / GetExitCodeProcess / FILETIME constants.
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_ERROR_ACCESS_DENIED = 5
_WIN_ERROR_INVALID_PARAMETER = 87
_WIN_STILL_ACTIVE = 259
_WIN_FILETIME_TICKS_PER_S = 10_000_000.0
_WIN_EPOCH_OFFSET_S = 11644473600.0

_T = TypeVar("_T")
_EMPTY_NAMES: frozenset[str] = frozenset()


def _parse_format_version(raw: object) -> tuple[int, int] | None:
    """Parse `mkdir_lock/v<MAJOR>.<MINOR>` into `(major, minor)`, or `None` if invalid."""
    if not isinstance(raw, str):
        return None
    m = _LOCK_FORMAT_RE.fullmatch(raw)
    if m is None:
        return None
    try:
        return int(m.group(1)), int(m.group(2))
    except ValueError:
        return None


def _is_compatible_format(record: dict[str, object]) -> bool:
    """Return `True` only for `mkdir_lock/v1.<minor>` records compatible with Spec v1.0."""
    parsed = _parse_format_version(record.get("format"))
    return parsed is not None and parsed[0] == _LOCK_FORMAT_MAJOR


def _new_lock_token() -> str:
    """Return a `strif`-style UTC-timestamped base36 ID with 96 bits of entropy."""
    now = datetime.now(UTC)
    n = secrets.randbits(_TOKEN_RAND_BITS)
    if n == 0:
        b36 = "0"
    else:
        digits: list[str] = []
        while n > 0:
            n, rem = divmod(n, 36)
            digits.append(_BASE36_CHARS[rem])
        b36 = "".join(reversed(digits))
    return f"{now:%Y%m%dT%H%M%SZ}-{now.microsecond:06d}-{b36}"


#
# ---- Scoped Process Liveness (Linux / macOS / Windows) ----


def _import_ctypes() -> Any | None:
    try:
        import ctypes
    except ImportError:
        return None
    return ctypes


@functools.lru_cache(maxsize=1)
def _macos_libc() -> Any | None:
    if sys.platform != "darwin":
        return None
    ct = _import_ctypes()
    if ct is None:
        return None
    try:
        libc = ct.CDLL(None, use_errno=True)
        c_size_p = ct.POINTER(ct.c_size_t)
        libc.sysctlbyname.argtypes = [
            ct.c_char_p,
            ct.c_void_p,
            c_size_p,
            ct.c_void_p,
            ct.c_size_t,
        ]
        libc.sysctlbyname.restype = ct.c_int
        libc.proc_pidinfo.argtypes = [
            ct.c_int,
            ct.c_int,
            ct.c_uint64,
            ct.c_void_p,
            ct.c_int,
        ]
        libc.proc_pidinfo.restype = ct.c_int
        return libc
    except (OSError, AttributeError):
        return None


@functools.lru_cache(maxsize=1)
def _win_kernel32() -> Any | None:
    if sys.platform != "win32":
        return None
    ct = _import_ctypes()
    if ct is None:
        return None
    win_dll = getattr(ct, "WinDLL", None)
    if win_dll is None:
        return None
    try:
        k32 = win_dll("kernel32", use_last_error=True)
        c_uint32_p = ct.POINTER(ct.c_uint32)
        c_uint64_p = ct.POINTER(ct.c_uint64)
        k32.GetTickCount64.argtypes = []
        k32.GetTickCount64.restype = ct.c_uint64
        k32.OpenProcess.argtypes = [ct.c_uint32, ct.c_int, ct.c_uint32]
        k32.OpenProcess.restype = ct.c_void_p
        k32.GetExitCodeProcess.argtypes = [ct.c_void_p, c_uint32_p]
        k32.GetExitCodeProcess.restype = ct.c_int
        k32.GetProcessTimes.argtypes = [
            ct.c_void_p,
            c_uint64_p,
            c_uint64_p,
            c_uint64_p,
            c_uint64_p,
        ]
        k32.GetProcessTimes.restype = ct.c_int
        k32.CloseHandle.argtypes = [ct.c_void_p]
        k32.CloseHandle.restype = ct.c_int
        return k32
    except (OSError, AttributeError):
        return None


@functools.lru_cache(maxsize=1)
def _local_boot_id() -> str | None:
    """Return an identifier for the current OS boot session, or `None` if unavailable."""
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            return (
                Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip() or None
            )
        return None
    if sys.platform == "darwin":
        ct = _import_ctypes()
        libc = _macos_libc()
        if ct is None or libc is None:
            return None
        sz = ct.c_size_t(0)
        if (
            libc.sysctlbyname(b"kern.bootsessionuuid", None, ct.byref(sz), None, 0) == 0
            and sz.value > 0
        ):
            buf = ct.create_string_buffer(sz.value)
            if libc.sysctlbyname(b"kern.bootsessionuuid", buf, ct.byref(sz), None, 0) == 0:
                if val := buf.value.decode("utf-8", errors="replace").strip():
                    return val
        tv, tv_sz = ct.create_string_buffer(16), ct.c_size_t(16)
        if (
            libc.sysctlbyname(b"kern.boottime", tv, ct.byref(tv_sz), None, 0) == 0
            and tv_sz.value >= 8
        ):
            return f"{_BOOT_PREFIX}{struct.unpack_from('@q', tv, 0)[0]}"
        return None
    if sys.platform == "win32":
        k32 = _win_kernel32()
        if k32 is not None:
            with contextlib.suppress(OSError, AttributeError):
                return f"{_BOOT_PREFIX}{int(time.time() - float(k32.GetTickCount64()) / 1000.0)}"
    return None


def _boot_ids_match(recorded: str | None, current: str | None) -> bool:
    """Compare two boot identifiers, tolerating ±5s jitter on `boot:<int>` fallbacks."""
    if recorded is None or current is None:
        return False
    if recorded == current:
        return True
    if recorded.startswith(_BOOT_PREFIX) and current.startswith(_BOOT_PREFIX):
        with contextlib.suppress(ValueError):
            delta = abs(int(recorded[len(_BOOT_PREFIX) :]) - int(current[len(_BOOT_PREFIX) :]))
            return delta <= _BOOT_FALLBACK_TOLERANCE_S
    return False


def _local_pidns() -> str | None:
    """Return the current Linux PID namespace identifier, or `None` on other platforms."""
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            return os.readlink("/proc/self/ns/pid") or None
    return None


def _linux_boot_time_s() -> int | None:
    """Read `btime` from `/proc/stat` without caching so NTP steps are reflected."""
    with contextlib.suppress(OSError, ValueError, IndexError):
        for line in Path("/proc/stat").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("btime "):
                return int(line.split()[1])
    return None


def _parse_linux_proc_stat(
    raw: str, *, clk_tck: int, boot_time_s: int | None
) -> tuple[bool, float | None, int | None] | None:
    """Parse `/proc/<pid>/stat` into `(alive, create_time_s, start_ticks)`."""
    rparen = raw.rfind(")")
    if rparen < 0:
        return None
    fields = raw[rparen + 2 :].split()
    if len(fields) < 20:
        return None
    if fields[0] in {"Z", "X", "x"}:
        return False, None, None
    try:
        ticks = int(fields[19])
    except ValueError:
        return True, None, None
    ct = (boot_time_s + ticks / clk_tck) if (boot_time_s is not None and clk_tck > 0) else None
    return True, ct, ticks


def _platform_pid_info(pid: int) -> tuple[bool, float | None, int | None] | None:
    """Query platform process state as `(alive, create_time_s, start_ticks)`, or `None`."""
    if sys.platform.startswith("linux"):
        try:
            raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except (FileNotFoundError, ProcessLookupError):
            # Fall through to os.kill(pid, 0) so /proc hidepid=2 / ProtectProc=invisible
            # never misclassifies another user's live process as dead.
            return None
        except OSError:
            return None
        sysconf = getattr(os, "sysconf", None)
        try:
            clk = int(sysconf("SC_CLK_TCK")) if sysconf is not None else 0
        except (ValueError, OSError, AttributeError):
            clk = 0
        return _parse_linux_proc_stat(raw, clk_tck=clk, boot_time_s=_linux_boot_time_s())

    if sys.platform == "darwin":
        ct = _import_ctypes()
        libc = _macos_libc()
        if ct is None or libc is None:
            return None
        buf = ct.create_string_buffer(_MACOS_PROC_BSDINFO_SIZE)
        ct.set_errno(0)
        if (
            int(libc.proc_pidinfo(pid, _MACOS_PROC_PIDTBSDINFO, 0, buf, _MACOS_PROC_BSDINFO_SIZE))
            >= _MACOS_PROC_BSDINFO_SIZE
        ):
            if struct.unpack_from("@I", buf, 4)[0] == _MACOS_SZOMB:
                return False, None, None
            sec, usec = struct.unpack_from("@QQ", buf, 120)
            return True, float(sec) + float(usec) / 1_000_000.0, None
        err = ct.get_errno()
        if err == errno.ESRCH:
            return False, None, None
        if err == errno.EPERM:
            return True, None, None
        return None

    if sys.platform == "win32":
        ct = _import_ctypes()
        k32 = _win_kernel32()
        set_last_error = getattr(ct, "set_last_error", None) if ct is not None else None
        get_last_error = getattr(ct, "get_last_error", None) if ct is not None else None
        if ct is None or k32 is None or set_last_error is None or get_last_error is None:
            return None
        set_last_error(0)
        handle = k32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
        if not handle:
            err = int(get_last_error())
            if err == _WIN_ERROR_ACCESS_DENIED:
                return True, None, None
            if err == _WIN_ERROR_INVALID_PARAMETER:
                return False, None, None
            return None
        try:
            code = ct.c_uint32(0)
            if not k32.GetExitCodeProcess(handle, ct.byref(code)):
                return True, None, None
            if code.value != _WIN_STILL_ACTIVE:
                return False, None, None
            c_ft, e_ft, k_ft, u_ft = (ct.c_uint64(0) for _ in range(4))
            if k32.GetProcessTimes(
                handle,
                ct.byref(c_ft),
                ct.byref(e_ft),
                ct.byref(k_ft),
                ct.byref(u_ft),
            ):
                return (
                    True,
                    c_ft.value / _WIN_FILETIME_TICKS_PER_S - _WIN_EPOCH_OFFSET_S,
                    None,
                )
            return True, None, None
        finally:
            k32.CloseHandle(handle)

    return None


def _process_identity_times(pid: int) -> tuple[float | None, int | None]:
    """Return `(create_time_s, start_ticks)` for a live local PID, or `(None, None)`."""
    info = _platform_pid_info(pid)
    return (info[1], info[2]) if (info is not None and info[0]) else (None, None)


def _probe_local_pid(
    pid: object,
    *,
    expected_create_time: float | None = None,
    expected_start_ticks: int | None = None,
) -> bool | None:
    """
    Return `True` if `pid` is alive and matches expected identity, `False` if
    strictly proven dead/recycled, or `None` if undetermined (fail closed).
    """
    if isinstance(pid, bool) or not isinstance(pid, int):
        return None
    max_pid = _MAX_WIN_PID if sys.platform == "win32" else _MAX_POSIX_PID
    if pid <= 0 or pid > max_pid:
        return None
    info = _platform_pid_info(pid)
    if info is None:
        if sys.platform.startswith("linux") or sys.platform == "darwin":
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            except PermissionError:
                return True
            except OSError:
                return None
            return True
        return None
    alive, actual_ct, actual_ticks = info
    if not alive:
        return False
    if expected_start_ticks is not None and actual_ticks is not None:
        return actual_ticks == expected_start_ticks
    if (
        expected_create_time is not None
        and actual_ct is not None
        and abs(actual_ct - expected_create_time) > _CREATE_TIME_TOLERANCE_S
    ):
        return False
    return True


def _build_owner_identity() -> dict[str, object]:
    """Return the current process's scoped owner-identity sub-object."""
    pid = os.getpid()
    create_time, start_ticks = _process_identity_times(pid)
    return {
        "pid": pid,
        "host": platform.node(),
        "boot_id": _local_boot_id(),
        "pidns": _local_pidns(),
        "create_time": create_time,
        "start_ticks": start_ticks,
    }


def _extract_valid_owner(record: dict[str, object]) -> dict[str, object] | None:
    """Return the validated `"owner"` sub-object from a `mkdir_lock/v1.x` record, or `None`."""
    raw_owner = record.get("owner")
    if not isinstance(raw_owner, dict):
        return None
    owner = {str(k): v for k, v in cast("dict[object, object]", raw_owner).items()}
    pid = owner.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int):
        return None
    if not isinstance(owner.get("host"), str):
        return None
    return owner


def _probe_owner_liveness(owner: dict[str, object]) -> bool | None:
    """
    Check whether a serialized `"owner"` identity object belongs to a live local process.

    Returns `False` only when the owner is strictly proven dead within the
    current `(host, boot_id, pidns, pid, start_ticks/create_time)` scope.
    Any missing, malformed, remote, or mismatched scope fails closed (`None`).
    """
    raw_host = owner.get("host")
    if not isinstance(raw_host, str) or not raw_host or raw_host != platform.node():
        return None
    cur_boot, raw_boot = _local_boot_id(), owner.get("boot_id")
    rec_boot = raw_boot if isinstance(raw_boot, str) and raw_boot else None
    if cur_boot is None or not _boot_ids_match(rec_boot, cur_boot):
        return None
    cur_pidns, raw_pidns = _local_pidns(), owner.get("pidns")
    rec_pidns = raw_pidns if isinstance(raw_pidns, str) and raw_pidns else None
    if sys.platform.startswith("linux"):
        if rec_pidns is None or cur_pidns is None or rec_pidns != cur_pidns:
            return None
    elif rec_pidns is not None or cur_pidns is not None:
        if rec_pidns != cur_pidns:
            return None
    raw_pid = owner.get("pid")
    if isinstance(raw_pid, bool) or not isinstance(raw_pid, int):
        return None
    raw_ticks = owner.get("start_ticks")
    ticks = (
        raw_ticks
        if isinstance(raw_ticks, int) and not isinstance(raw_ticks, bool) and raw_ticks >= 0
        else None
    )
    raw_ct = owner.get("create_time")
    ct: float | None = None
    if isinstance(raw_ct, (int, float, str)) and not isinstance(raw_ct, bool):
        with contextlib.suppress(ValueError, OverflowError):
            parsed = float(raw_ct)
            ct = parsed if math.isfinite(parsed) else None
    return _probe_local_pid(raw_pid, expected_create_time=ct, expected_start_ticks=ticks)


#
# ---- Public Types and Argument Validation ----


class LockTimeoutError(RuntimeError):
    """
    Raised when a lock cannot be acquired within the requested timeout.

    Inherits from `RuntimeError` rather than `OSError`/`TimeoutError` so
    internal `except OSError:` handlers around filesystem calls never
    accidentally swallow a lock timeout.
    """


@dataclass(frozen=True)
class MkdirLock:
    """
    Token- and inode-bound handle returned by `acquire_mkdir_lock()` for split
    acquire/release lock flows.

    See https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
    for design rationale and the `mkdir_lock/v1.0` format and protocol specification.
    """

    lock_path: Path
    token: str | None = None
    dev: int | None = None
    ino: int | None = None

    def release(self) -> bool:
        """
        Release this lock if `lock_path` is still owned by this holder.
        """
        return release_mkdir_lock(
            self.lock_path, token=self.token, expected_dev=self.dev, expected_ino=self.ino
        )


@dataclass(frozen=True)
class _LockInspection:
    kind: Literal["absent", "valid", "not_a_dir", "unexpected"]
    dev: int = 0
    ino: int = 0
    mtime: float = 0.0
    info: dict[str, object] | None = None
    detail: str = ""

    @property
    def safe_token(self) -> str | None:
        raw = self.info.get("token") if self.info is not None else None
        return raw if isinstance(raw, str) and _SAFE_TOKEN_RE.fullmatch(raw) else None

    @property
    def owner(self) -> dict[str, object] | None:
        return _extract_valid_owner(self.info) if self.info is not None else None


def _validate_lock_path(lock_path: str | os.PathLike[str]) -> Path:
    raw = os.fspath(lock_path)
    if not raw:
        raise ValueError(f"invalid lock path name: {raw!r}")
    seps = os.sep + (os.altsep or "")
    trimmed = raw.rstrip(seps)
    if not trimmed:
        raise ValueError(f"invalid lock path name: {raw!r}")
    last_sep = max((trimmed.rfind(sep) for sep in seps), default=-1)
    raw_tail = trimmed[last_sep + 1 :]
    if raw_tail in {".", ".."}:
        raise ValueError(f"invalid lock path name: {raw!r}")
    path = Path(raw)
    if not path.name or path.name in {".", ".."}:
        raise ValueError(f"invalid lock path name: {path}")
    if not path.is_absolute():
        anchored = Path(os.getcwd()) / path
        path = anchored if anchored.is_absolute() else Path(os.path.abspath(raw))
    return path


def _validate_timing(timeout: float, poll_interval: float) -> None:
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError(f"timeout must be a finite non-negative number, got {timeout!r}")
    if not math.isfinite(poll_interval) or poll_interval < 0:
        raise ValueError(
            f"poll_interval must be a finite non-negative number, got {poll_interval!r}"
        )


#
# ---- Ephemeral `.<name>.locktmp/` and Flat Directory Helpers ----


def _locktmp_dir(lock_path: Path) -> Path:
    return lock_path.parent / f".{lock_path.name}{_LOCKTMP_SUFFIX}"


def _is_symlink_or_reparse_point(st: os.stat_result) -> bool:
    """Return `True` for POSIX symlinks and Windows symlinks / NTFS junctions / reparse points."""
    return (
        stat.S_ISLNK(st.st_mode)
        or bool(getattr(st, "st_reparse_tag", 0))
        or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)
    )


def _open_dir_nofollow(path: Path) -> int:
    return os.open(path, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)


def _dir_handle_matches_live_path(
    path: Path, dir_fd: int, fst: os.stat_result, *, raise_on_error: bool = False
) -> bool:
    try:
        if os.fstat(dir_fd).st_nlink == 0:
            return False
        live = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        if raise_on_error:
            raise
        return False
    return (
        not _is_symlink_or_reparse_point(live)
        and stat.S_ISDIR(live.st_mode)
        and (live.st_dev, live.st_ino) == (fst.st_dev, fst.st_ino)
    )


def _retry_win_permission(op: Callable[[], _T], *, deadline: float | None = None) -> _T:
    effective_deadline = deadline
    while True:
        try:
            return op()
        except PermissionError:
            if sys.platform != "win32":
                raise
            if effective_deadline is None:
                effective_deadline = time.monotonic() + _WIN_RETRY_S
            if (remaining := effective_deadline - time.monotonic()) <= 0:
                raise
            time.sleep(min(_WIN_RETRY_POLL_S, remaining))


def _is_locktmp_race_error(exc: OSError) -> bool:
    return isinstance(exc, FileNotFoundError) or exc.errno in _LOCKTMP_RACE_ERRNOS


def _locktmp_retry_backoff(attempt: int) -> None:
    if attempt >= 4:
        time.sleep(0.001)


def _ensure_locktmp_dir(lock_path: Path) -> Path:
    """Ensure `<parent>/.<name>.locktmp` exists as a real directory (refusing symlinks/non-dirs)."""
    locktmp = _locktmp_dir(lock_path)
    for attempt in range(_LOCKTMP_RACE_RETRIES):
        try:
            _retry_win_permission(functools.partial(os.mkdir, locktmp))
            return locktmp
        except FileExistsError:
            try:
                st = os.lstat(locktmp)
            except FileNotFoundError:
                _locktmp_retry_backoff(attempt)
                continue
            if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
                raise NotADirectoryError(
                    f"lock administration path is not a directory: {locktmp}"
                ) from None
            return locktmp
    st = os.lstat(locktmp)
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        raise NotADirectoryError(f"lock administration path is not a directory: {locktmp}")
    return locktmp


def _try_remove_empty_locktmp(lock_path: Path) -> None:
    """Best-effort atomic removal of `<parent>/.<name>.locktmp` when empty."""
    locktmp = _locktmp_dir(lock_path)
    try:
        st = os.lstat(locktmp)
    except OSError:
        return
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        return
    with contextlib.suppress(OSError):
        os.rmdir(locktmp)


def _create_empty_exclusive_file(path: Path) -> None:
    with path.open("x", encoding="utf-8"):
        pass


def _probe_fs_now(lock_path: Path) -> float:
    probe: Path | None = None
    candidate = _locktmp_dir(lock_path) / f"clean-{_new_lock_token()}"
    create_op = functools.partial(_create_empty_exclusive_file, candidate)
    try:
        for attempt in range(_LOCKTMP_RACE_RETRIES):
            try:
                _ensure_locktmp_dir(lock_path)
                _retry_win_permission(create_op)
                probe = candidate
                return os.lstat(candidate).st_mtime
            except OSError as exc:
                if (
                    _is_locktmp_race_error(exc)
                    and attempt + 1 < _LOCKTMP_RACE_RETRIES
                    and lock_path.parent.is_dir()
                ):
                    _locktmp_retry_backoff(attempt)
                    continue
                return time.time()
        return time.time()
    except OSError:
        return time.time()
    finally:
        if probe is not None:
            with contextlib.suppress(OSError):
                probe.unlink()
        _try_remove_empty_locktmp(lock_path)


@contextlib.contextmanager
def _serialize_in_process_release(lock_path: Path) -> Generator[None, None, None]:
    key = os.path.normcase(os.path.join(os.path.realpath(lock_path.parent), lock_path.name))
    with _RELEASE_LOCKS_GUARD:
        entry = _RELEASE_LOCKS.get(key)
        if entry is None:
            guard = threading.Lock()
            _RELEASE_LOCKS[key] = (guard, 1)
        else:
            guard, count = entry
            _RELEASE_LOCKS[key] = (guard, count + 1)
    try:
        with guard:
            yield
    finally:
        with _RELEASE_LOCKS_GUARD:
            cur_guard, count = _RELEASE_LOCKS[key]
            if count <= 1:
                del _RELEASE_LOCKS[key]
            else:
                _RELEASE_LOCKS[key] = (cur_guard, count - 1)


def _touch_dir_nofollow(path: Path) -> bool:
    try:
        if _PINNED_DIR_HANDLES and os.utime in os.supports_fd:
            fd = _open_dir_nofollow(path)
            try:
                os.utime(fd, None)
            finally:
                os.close(fd)
            return True
        st = os.lstat(path)
        if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
            return False
        if os.utime in os.supports_follow_symlinks:
            os.utime(path, None, follow_symlinks=False)
        else:
            os.utime(path, None)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return False
        try:
            st = os.lstat(path)
        except OSError:
            return False
        return stat.S_ISDIR(st.st_mode) and not _is_symlink_or_reparse_point(st)


def _refresh_verified_dead_dir_mtime(
    lock_path: Path, cur_insp: _LockInspection, *, raise_on_error: bool = False
) -> Literal["ok", "absent", "failed"]:
    """Refresh `lock_path`'s mtime before quarantining so `stale-<token>` is never born expired."""
    if _PINNED_DIR_HANDLES and os.utime in os.supports_fd:
        try:
            dir_fd = _open_dir_nofollow(lock_path)
        except FileNotFoundError:
            return "absent"
        except OSError as exc:
            if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                return "failed"
            if raise_on_error:
                raise
            return "failed"
        try:
            fst = os.fstat(dir_fd)
            if (
                fst.st_nlink == 0
                or not _dir_handle_matches_live_path(
                    lock_path, dir_fd, fst, raise_on_error=raise_on_error
                )
                or (cur_insp.ino != 0 and (fst.st_dev, fst.st_ino) != (cur_insp.dev, cur_insp.ino))
            ):
                return "failed"
            os.utime(dir_fd, None)
            return "ok"
        except FileNotFoundError:
            return "absent"
        except OSError:
            if raise_on_error:
                raise
            return "failed"
        finally:
            os.close(dir_fd)

    try:
        st = os.lstat(lock_path)
    except FileNotFoundError:
        return "absent"
    except OSError:
        if raise_on_error:
            raise
        return "failed"
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        return "failed"
    if cur_insp.ino != 0 and (st.st_dev, st.st_ino) != (cur_insp.dev, cur_insp.ino):
        return "failed"
    try:
        if os.utime in os.supports_follow_symlinks:
            os.utime(lock_path, None, follow_symlinks=False)
        else:
            os.utime(lock_path, None)
    except FileNotFoundError:
        return "absent"
    except OSError:
        if raise_on_error:
            raise
        return "failed"
    return "ok"


def _remove_flat_dir(detached: Path) -> None:
    if _PINNED_DIR_HANDLES:
        try:
            dir_fd = _open_dir_nofollow(detached)
        except FileNotFoundError:
            return
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise NotADirectoryError(f"refusing to remove symlink: {detached}") from exc
            raise
        try:
            with contextlib.suppress(FileNotFoundError):
                if not stat.S_ISREG(
                    os.stat(LOCK_INFO_FILE_NAME, dir_fd=dir_fd, follow_symlinks=False).st_mode
                ):
                    raise OSError(
                        f"refusing to remove non-regular {LOCK_INFO_FILE_NAME!r} in {detached}"
                    )
                _retry_win_permission(
                    functools.partial(os.unlink, LOCK_INFO_FILE_NAME, dir_fd=dir_fd)
                )
        finally:
            os.close(dir_fd)
    else:  # pragma: no cover -- Windows fallback
        try:
            st = os.lstat(detached)
        except FileNotFoundError:
            return
        if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
            raise NotADirectoryError(f"refusing to remove non-directory: {detached}")
        file_path = detached / LOCK_INFO_FILE_NAME
        with contextlib.suppress(FileNotFoundError):
            fst = os.lstat(file_path)
            if _is_symlink_or_reparse_point(fst) or not stat.S_ISREG(fst.st_mode):
                raise OSError(
                    f"refusing to remove non-regular {LOCK_INFO_FILE_NAME!r} in {detached}"
                )
            _retry_win_permission(functools.partial(os.unlink, file_path))
    with contextlib.suppress(FileNotFoundError):
        _retry_win_permission(functools.partial(os.rmdir, detached))


def _is_valid_lock_name(raw: object) -> bool:
    if not isinstance(raw, str) or not raw:
        return False
    if "\x00" in raw or raw in {".", ".."} or os.sep in raw:
        return False
    return not (os.altsep and os.altsep in raw)


def _owner_lock_name_matches(lock_path: Path, locktmp: Path, rec_lock_name: object) -> bool:
    if not _is_valid_lock_name(rec_lock_name):
        return False
    assert isinstance(rec_lock_name, str)
    if rec_lock_name == lock_path.name:
        return True
    # On case-insensitive or Unicode-normalizing volumes, different spellings of the same
    # lock name share the exact same `.<name>.locktmp` directory inode without following symlinks.
    try:
        alt_locktmp = lock_path.parent / f".{rec_lock_name}{_LOCKTMP_SUFFIX}"
        st_locktmp = os.lstat(locktmp)
        st_alt = os.lstat(alt_locktmp)
    except (OSError, ValueError):
        return False
    if (
        _is_symlink_or_reparse_point(st_locktmp)
        or _is_symlink_or_reparse_point(st_alt)
        or not stat.S_ISDIR(st_locktmp.st_mode)
        or not stat.S_ISDIR(st_alt.st_mode)
    ):
        return False
    return st_locktmp.st_ino != 0 and (st_locktmp.st_dev, st_locktmp.st_ino) == (
        st_alt.st_dev,
        st_alt.st_ino,
    )


def _is_matching_sidecar_info(
    info: dict[str, object],
    lock_path: Path,
    locktmp: Path,
    *,
    kind: Literal["stage", "stale", "clean"],
    suffix_token: str | None,
) -> bool:
    if not _is_compatible_format(info):
        return False
    if _extract_valid_owner(info) is None:
        return False
    tok = info.get("token")
    if not isinstance(tok, str) or not _SAFE_TOKEN_RE.fullmatch(tok):
        return False
    if not _owner_lock_name_matches(lock_path, locktmp, info.get("lock_name")):
        return False
    if kind in {"stage", "stale"}:
        return suffix_token is not None and tok == suffix_token
    # kind == "clean"
    return suffix_token is None or tok == suffix_token


def _verify_sidecar_dir_fd(
    dir_fd: int,
    lock_path: Path,
    locktmp: Path,
    *,
    kind: Literal["stage", "stale", "clean"],
    suffix_token: str | None,
) -> Literal["empty", "valid", "skip"]:
    entries = os.listdir(dir_fd)
    if not entries:
        return "empty" if kind in {"stage", "clean"} else "skip"
    if entries != [LOCK_INFO_FILE_NAME]:
        return "skip"
    status, info, _detail = _read_lock_info_fd(dir_fd)
    if status != "ok" or info is None:
        return "skip"
    return (
        "valid"
        if _is_matching_sidecar_info(info, lock_path, locktmp, kind=kind, suffix_token=suffix_token)
        else "skip"
    )


def _verify_sidecar_dir_win(
    dir_path: Path,
    lock_path: Path,
    locktmp: Path,
    *,
    kind: Literal["stage", "stale", "clean"],
    suffix_token: str | None,
) -> Literal["empty", "valid", "skip"]:  # pragma: no cover -- Windows fallback
    try:
        st = os.lstat(dir_path)
    except OSError:
        return "skip"
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        return "skip"
    try:
        entries = os.listdir(dir_path)
    except OSError:
        return "skip"
    if not entries:
        return "empty" if kind in {"stage", "clean"} else "skip"
    if entries != [LOCK_INFO_FILE_NAME]:
        return "skip"
    rec_path = dir_path / LOCK_INFO_FILE_NAME
    try:
        rst = os.lstat(rec_path)
        if (
            _is_symlink_or_reparse_point(rst)
            or not stat.S_ISREG(rst.st_mode)
            or rst.st_size > _MAX_OWNER_BYTES
        ):
            return "skip"
        with rec_path.open("rb") as fh:
            raw = fh.read(_MAX_OWNER_BYTES + 1)
        if len(raw) > _MAX_OWNER_BYTES:
            return "skip"
        info = _parse_lock_info(raw)
        live = os.lstat(dir_path)
    except OSError:
        return "skip"
    if (
        _is_symlink_or_reparse_point(live)
        or not stat.S_ISDIR(live.st_mode)
        or (st.st_ino != 0 and (live.st_dev, live.st_ino) != (st.st_dev, st.st_ino))
    ):
        return "skip"
    if info is None:
        return "skip"
    return (
        "valid"
        if _is_matching_sidecar_info(info, lock_path, locktmp, kind=kind, suffix_token=suffix_token)
        else "skip"
    )


def _remove_verified_cleanup_dir(
    cleanup_path: Path,
    lock_path: Path,
    locktmp: Path,
    *,
    suffix_token: str | None,
) -> bool:
    if _PINNED_DIR_HANDLES:
        try:
            dir_fd = _open_dir_nofollow(cleanup_path)
        except FileNotFoundError:
            return False
        try:
            verdict = _verify_sidecar_dir_fd(
                dir_fd, lock_path, locktmp, kind="clean", suffix_token=suffix_token
            )
            if verdict == "skip":
                return False
            if verdict == "valid":
                with contextlib.suppress(FileNotFoundError):
                    if not stat.S_ISREG(
                        os.stat(LOCK_INFO_FILE_NAME, dir_fd=dir_fd, follow_symlinks=False).st_mode
                    ):
                        return False
                    _retry_win_permission(
                        functools.partial(os.unlink, LOCK_INFO_FILE_NAME, dir_fd=dir_fd)
                    )
        finally:
            os.close(dir_fd)
    else:  # pragma: no cover -- Windows fallback
        verdict = _verify_sidecar_dir_win(
            cleanup_path, lock_path, locktmp, kind="clean", suffix_token=suffix_token
        )
        if verdict == "skip":
            return False
        if verdict == "valid":
            file_path = cleanup_path / LOCK_INFO_FILE_NAME
            with contextlib.suppress(FileNotFoundError):
                fst = os.lstat(file_path)
                if _is_symlink_or_reparse_point(fst) or not stat.S_ISREG(fst.st_mode):
                    return False
                _retry_win_permission(functools.partial(os.unlink, file_path))
    with contextlib.suppress(FileNotFoundError):
        _retry_win_permission(functools.partial(os.rmdir, cleanup_path))
    return True


def _prune_verified_sidecar_dir(
    lock_path: Path,
    locktmp: Path,
    entry_path: Path,
    *,
    kind: Literal["stage", "stale", "clean"],
    suffix_token: str | None,
    retention_s: float,
    now_s: float,
) -> bool:
    if _PINNED_DIR_HANDLES:
        try:
            dir_fd = _open_dir_nofollow(entry_path)
        except FileNotFoundError:
            return False
        try:
            fst = os.fstat(dir_fd)
            if (now_s - fst.st_mtime) <= retention_s or not _dir_handle_matches_live_path(
                entry_path, dir_fd, fst
            ):
                return False
            verdict = _verify_sidecar_dir_fd(
                dir_fd, lock_path, locktmp, kind=kind, suffix_token=suffix_token
            )
        finally:
            os.close(dir_fd)
    else:  # pragma: no cover -- Windows fallback
        try:
            st = os.lstat(entry_path)
        except FileNotFoundError:
            return False
        if (
            _is_symlink_or_reparse_point(st)
            or not stat.S_ISDIR(st.st_mode)
            or (now_s - st.st_mtime) <= retention_s
        ):
            return False
        verdict = _verify_sidecar_dir_win(
            entry_path, lock_path, locktmp, kind=kind, suffix_token=suffix_token
        )

    if verdict == "skip":
        return False
    if verdict == "empty":
        with contextlib.suppress(FileNotFoundError):
            _retry_win_permission(functools.partial(os.rmdir, entry_path))
            return True
        return False
    if kind == "clean":
        return _remove_verified_cleanup_dir(entry_path, lock_path, locktmp, suffix_token=None)
    # Atomically detach stage-* and stale-* to a unique clean-<id> BEFORE unlinking
    # lock_info.json so a paused waiter can never publish a partially pruned empty stage dir.
    cleanup_path = locktmp / f"clean-{_new_lock_token()}"
    try:
        _retry_win_permission(functools.partial(os.rename, entry_path, cleanup_path))
    except FileNotFoundError:
        return False
    _remove_verified_cleanup_dir(cleanup_path, lock_path, locktmp, suffix_token=suffix_token)
    return True


def _publish_reclaim_guard(
    lock_path: Path, target_token: str, *, raise_on_error: bool = False
) -> Path | None:
    """Atomically publish a regular-file hazard pointer inside `.<name>.locktmp/`."""
    encoded = json.dumps(
        {
            "format": LOCK_FORMAT_VERSION,
            "kind": "reclaim_guard",
            "lock_name": lock_path.name,
            "target_token": target_token,
            "owner": _build_owner_identity(),
        },
        sort_keys=True,
    ).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC
    locktmp = _locktmp_dir(lock_path)
    tmp_path = locktmp / f"clean-{_new_lock_token()}"
    guard_path = locktmp / f"guard-{_new_lock_token()}"
    open_op = functools.partial(os.open, tmp_path, flags, 0o644)
    fd = -1
    rename_started = False
    try:
        for attempt in range(_LOCKTMP_RACE_RETRIES):
            try:
                _ensure_locktmp_dir(lock_path)
                fd = _retry_win_permission(open_op)
                break
            except OSError as exc:
                if (
                    _is_locktmp_race_error(exc)
                    and attempt + 1 < _LOCKTMP_RACE_RETRIES
                    and lock_path.parent.is_dir()
                ):
                    _locktmp_retry_backoff(attempt)
                    continue
                raise
        written = 0
        while written < len(encoded):
            n = os.write(fd, encoded[written:])
            if n <= 0:
                raise OSError("short write while writing reclaim guard")
            written += n
        fd_to_close = fd
        fd = -1
        os.close(fd_to_close)
        rename_started = True
        _retry_win_permission(functools.partial(os.rename, tmp_path, guard_path))
        return guard_path
    except OSError as exc:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        if rename_started:
            with contextlib.suppress(OSError):
                os.unlink(guard_path)
        _try_remove_empty_locktmp(lock_path)
        if raise_on_error:
            raise
        log.debug("Could not publish reclaim guard for %s: %s", lock_path, exc)
        return None
    except BaseException:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        if rename_started:
            with contextlib.suppress(OSError):
                os.unlink(guard_path)
        _try_remove_empty_locktmp(lock_path)
        raise


def _unlink_reclaim_guard(guard_path: Path) -> None:
    with contextlib.suppress(FileNotFoundError, OSError):
        _retry_win_permission(functools.partial(os.unlink, guard_path))


def _read_reclaim_guard_file(
    guard_path: Path,
) -> tuple[Literal["ok", "absent", "unreadable"], dict[str, object] | None]:
    raw_bytes: bytes
    if _PINNED_DIR_HANDLES:
        try:
            fd = os.open(guard_path, os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK)
        except FileNotFoundError:
            return "absent", None
        except OSError:
            return "unreadable", None
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size > _MAX_OWNER_BYTES:
                return "unreadable", None
            buf = bytearray()
            while len(buf) <= _MAX_OWNER_BYTES and (chunk := os.read(fd, 65_536)):
                buf.extend(chunk)
            if len(buf) > _MAX_OWNER_BYTES:
                return "unreadable", None
            raw_bytes = bytes(buf)
        except OSError:
            return "unreadable", None
        finally:
            os.close(fd)
    else:  # pragma: no cover -- Windows fallback
        try:
            st = os.lstat(guard_path)
        except FileNotFoundError:
            return "absent", None
        except OSError:
            return "unreadable", None
        if (
            _is_symlink_or_reparse_point(st)
            or not stat.S_ISREG(st.st_mode)
            or st.st_size > _MAX_OWNER_BYTES
        ):
            return "unreadable", None
        try:
            with guard_path.open("rb") as fh:
                raw_bytes = fh.read(_MAX_OWNER_BYTES + 1)
        except FileNotFoundError:
            return "absent", None
        except OSError:
            return "unreadable", None
        if len(raw_bytes) > _MAX_OWNER_BYTES:
            return "unreadable", None

    try:
        decoded = cast(object, json.loads(raw_bytes.decode("utf-8")))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return "unreadable", None
    if not isinstance(decoded, dict):
        return "unreadable", None
    return "ok", {str(k): v for k, v in cast("dict[object, object]", decoded).items()}


def _is_valid_reclaim_guard_schema(guard: dict[str, object]) -> bool:
    return (
        _is_compatible_format(guard)
        and guard.get("kind") == "reclaim_guard"
        and _is_valid_lock_name(guard.get("lock_name"))
        and _extract_valid_owner(guard) is not None
    )


def _list_locktmp_entries(locktmp: Path) -> tuple[Literal["ok", "absent", "error"], list[str]]:
    """List entry names inside `locktmp` without following symlinks or reparse points."""
    if _PINNED_DIR_HANDLES:
        try:
            dir_fd = _open_dir_nofollow(locktmp)
        except FileNotFoundError:
            return "absent", []
        except OSError:
            return "error", []
        try:
            return "ok", os.listdir(dir_fd)
        except OSError:
            return "error", []
        finally:
            os.close(dir_fd)
    try:  # pragma: no cover -- Windows fallback
        st = os.lstat(locktmp)
    except FileNotFoundError:
        return "absent", []
    except OSError:
        return "error", []
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        return "error", []
    try:
        return "ok", os.listdir(locktmp)
    except FileNotFoundError:
        return "absent", []
    except OSError:
        return "error", []


def _scan_reclaim_guards(
    lock_path: Path,
    *,
    exclude_names: frozenset[str] = _EMPTY_NAMES,
    prune_dead: bool = True,
) -> tuple[bool, set[str]]:
    """
    Scan `.<name>.locktmp/` for active `guard-*` hazard pointers.

    Returns `(block_all_stale, blocked_stale_tokens)`. Because all spellings of
    the same lock on case-insensitive volumes map to the same `.<name>.locktmp/`
    directory and guard entries carry no lock-name prefix, guards are matched by
    `target_token` regardless of path casing. Any unreadable (including `ESTALE`),
    non-regular, symlink/reparse, or malformed guard—or an unreadable/symlinked
    `locktmp`—fails closed (`block_all_stale = True`) and is left intact. Only
    verified guards whose owning process is strictly proven dead (`False`) are
    unlinked.
    """
    locktmp = _locktmp_dir(lock_path)
    block_all_stale = False
    blocked_tokens: set[str] = set()
    list_status, names = _list_locktmp_entries(locktmp)
    if list_status == "absent":
        return False, blocked_tokens
    if list_status != "ok":
        return True, blocked_tokens

    guard_names = [
        name for name in names if name not in exclude_names and name.startswith("guard-")
    ]
    for name in guard_names:
        guard_path = locktmp / name
        status, guard = _read_reclaim_guard_file(guard_path)
        if status == "absent":
            continue
        guard_owner = _extract_valid_owner(guard) if guard is not None else None
        if (
            status != "ok"
            or guard is None
            or guard_owner is None
            or not _is_valid_reclaim_guard_schema(guard)
        ):
            block_all_stale = True
            continue
        alive = _probe_owner_liveness(guard_owner)
        if alive is False:
            if (
                prune_dead
                and _GUARD_ENTRY_RE.fullmatch(name) is not None
                and _owner_lock_name_matches(lock_path, locktmp, guard.get("lock_name"))
            ):
                _unlink_reclaim_guard(guard_path)
            continue
        target_tok = guard.get("target_token")
        if isinstance(target_tok, str) and _SAFE_TOKEN_RE.fullmatch(target_tok):
            blocked_tokens.add(target_tok)
        else:
            block_all_stale = True
    return block_all_stale, blocked_tokens


def _prune_expired_sidecars(
    lock_path: Path,
    retention_s: float,
    *,
    now_s: float | None = None,
    exclude_names: frozenset[str] = _EMPTY_NAMES,
) -> bool:
    locktmp = _locktmp_dir(lock_path)
    list_status, names = _list_locktmp_entries(locktmp)
    if list_status == "absent":
        return False
    if list_status != "ok":
        log.debug("Could not scan %s for expired lock sidecars", locktmp)
        return False

    stage_or_clean: list[tuple[Path, Literal["stage", "clean"], str | None, float]] = []
    stale_candidates: list[tuple[Path, str, float]] = []
    clean_files: list[tuple[Path, float]] = []
    saw_guard = False
    pruned_any = False

    for name in names:
        if name in exclude_names:
            continue
        if name.startswith("guard-"):
            saw_guard = True
            continue
        m_stage = _STAGE_ENTRY_RE.fullmatch(name)
        m_stale = None if m_stage else _STALE_ENTRY_RE.fullmatch(name)
        m_clean = None if (m_stage or m_stale) else _CLEAN_ENTRY_RE.fullmatch(name)
        if not (m_stage or m_stale or m_clean):
            continue
        entry_path = locktmp / name
        with contextlib.suppress(OSError):
            est = os.lstat(entry_path)
            if _is_symlink_or_reparse_point(est):
                continue
            if stat.S_ISDIR(est.st_mode):
                if m_stage is not None:
                    stage_or_clean.append((entry_path, "stage", m_stage.group(1), est.st_mtime))
                elif m_clean is not None:
                    stage_or_clean.append((entry_path, "clean", None, est.st_mtime))
                elif m_stale is not None:
                    stale_candidates.append((entry_path, m_stale.group(1), est.st_mtime))
            elif m_clean is not None and stat.S_ISREG(est.st_mode):
                clean_files.append((entry_path, est.st_mtime))

    if not stage_or_clean and not stale_candidates and not clean_files and not saw_guard:
        if not names:
            _try_remove_empty_locktmp(lock_path)
        return False

    resolved_now = now_s
    if (stage_or_clean or stale_candidates or clean_files) and resolved_now is None:
        resolved_now = _probe_fs_now(lock_path)

    for entry_path, kind, suffix_tok, est_mtime in stage_or_clean:
        assert resolved_now is not None
        if (resolved_now - est_mtime) > retention_s:
            with contextlib.suppress(OSError):
                if _prune_verified_sidecar_dir(
                    lock_path,
                    locktmp,
                    entry_path,
                    kind=kind,
                    suffix_token=suffix_tok,
                    retention_s=retention_s,
                    now_s=resolved_now,
                ):
                    pruned_any = True

    for file_path, est_mtime in clean_files:
        assert resolved_now is not None
        if (resolved_now - est_mtime) > retention_s:
            with contextlib.suppress(OSError):
                status, guard = _read_reclaim_guard_file(file_path)
                guard_owner = _extract_valid_owner(guard) if guard is not None else None
                if (
                    status == "ok"
                    and guard is not None
                    and guard_owner is not None
                    and _is_valid_reclaim_guard_schema(guard)
                    and _owner_lock_name_matches(lock_path, locktmp, guard.get("lock_name"))
                    and _probe_owner_liveness(guard_owner) is False
                ):
                    _unlink_reclaim_guard(file_path)
                    pruned_any = True

    expired_stale = [
        (stale_path, tok)
        for stale_path, tok, est_mtime in stale_candidates
        if resolved_now is not None and (resolved_now - est_mtime) > retention_s
    ]
    if expired_stale or saw_guard:
        # Initial scan cleans up dead guards and fast-skips blocked tokens before publishing a guard.
        block_all, blocked_tokens = _scan_reclaim_guards(lock_path, prune_dead=True)
        for stale_path, tok in expired_stale:
            if block_all or tok in blocked_tokens:
                continue
            # Serialize stale-<tok> pruning with a hazard guard so a paused concurrent pruner
            # can never detach a freshly recreated stale-<tok> while a reclaimer holds a guard.
            guard_path = _publish_reclaim_guard(lock_path, tok)
            if guard_path is None:
                continue
            try:
                g_block_all, g_blocked = _scan_reclaim_guards(
                    lock_path,
                    exclude_names=frozenset({guard_path.name}),
                    prune_dead=True,
                )
                if g_block_all or tok in g_blocked:
                    continue
                assert resolved_now is not None
                with contextlib.suppress(OSError):
                    if _prune_verified_sidecar_dir(
                        lock_path,
                        locktmp,
                        stale_path,
                        kind="stale",
                        suffix_token=tok,
                        retention_s=retention_s,
                        now_s=resolved_now,
                    ):
                        pruned_any = True
            finally:
                _unlink_reclaim_guard(guard_path)
    _try_remove_empty_locktmp(lock_path)
    return pruned_any


#
# ---- 1-Syscall Directory Lock Protocol ----


def _prepare_stage_dir(lock_path: Path, token: str) -> tuple[Path, os.stat_result]:
    encoded = json.dumps(
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": lock_path.name,
            "token": token,
            "acquired_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "owner": _build_owner_identity(),
        },
        sort_keys=True,
    ).encode("utf-8")
    candidate = _locktmp_dir(lock_path) / f"stage-{token}"
    mkdir_op = functools.partial(os.mkdir, candidate)
    stage_dir: Path | None = None
    fd = -1
    try:
        for attempt in range(_LOCKTMP_RACE_RETRIES):
            try:
                _ensure_locktmp_dir(lock_path)
                _retry_win_permission(mkdir_op)
                stage_dir = candidate
                break
            except OSError as exc:
                if (
                    _is_locktmp_race_error(exc)
                    and attempt + 1 < _LOCKTMP_RACE_RETRIES
                    and lock_path.parent.is_dir()
                ):
                    _locktmp_retry_backoff(attempt)
                    continue
                raise
        assert stage_dir is not None
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC
        fd = os.open(stage_dir / LOCK_INFO_FILE_NAME, flags, 0o644)
        written = 0
        while written < len(encoded):
            n = os.write(fd, encoded[written:])
            if n <= 0:
                raise OSError("short write while staging lock owner record")
            written += n
        # Detach fd before closing so an NFS flush error on close() never triggers a
        # second os.close() (which would mask the original error with EBADF or close a reused fd).
        fd_to_close = fd
        fd = -1
        os.close(fd_to_close)
        return stage_dir, os.lstat(stage_dir)
    except BaseException:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        if stage_dir is not None:
            with contextlib.suppress(OSError):
                _remove_flat_dir(stage_dir)
        _try_remove_empty_locktmp(lock_path)
        raise


def _parse_lock_info_with_detail(raw: bytes) -> tuple[dict[str, object] | None, str]:
    try:
        decoded = cast(object, json.loads(raw.decode("utf-8")))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, f"invalid {LOCK_INFO_FILE_NAME}"
    if not isinstance(decoded, dict):
        return None, f"invalid {LOCK_INFO_FILE_NAME}"
    info = {str(k): v for k, v in cast("dict[object, object]", decoded).items()}
    raw_fmt = info.get("format")
    parsed_fmt = _parse_format_version(raw_fmt)
    if parsed_fmt is None:
        if isinstance(raw_fmt, str) and raw_fmt:
            shown = raw_fmt if len(raw_fmt) <= 64 else f"{raw_fmt[:61]}..."
            return None, f"unsupported lock format {shown!r}"
        return None, f"missing or invalid lock format in {LOCK_INFO_FILE_NAME}"
    if parsed_fmt[0] != _LOCK_FORMAT_MAJOR:
        return None, f"unsupported lock format {raw_fmt!r}"
    tok = info.get("token")
    if not isinstance(tok, str) or not _SAFE_TOKEN_RE.fullmatch(tok):
        return None, f"invalid {LOCK_INFO_FILE_NAME}"
    if _extract_valid_owner(info) is None:
        return None, f"invalid {LOCK_INFO_FILE_NAME}"
    return info, ""


def _parse_lock_info(raw: bytes) -> dict[str, object] | None:
    info, _detail = _parse_lock_info_with_detail(raw)
    return info


def _read_lock_info_fd(
    dir_fd: int,
    *,
    raise_on_error: bool = False,
) -> tuple[Literal["ok", "missing", "error"], dict[str, object] | None, str]:
    try:
        rec_fd = os.open(
            LOCK_INFO_FILE_NAME,
            os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
            dir_fd=dir_fd,
        )
    except FileNotFoundError:
        return "missing", None, f"lock directory is missing {LOCK_INFO_FILE_NAME}"
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.ENOTDIR, errno.EISDIR}:
            return "error", None, f"invalid {LOCK_INFO_FILE_NAME}"
        if raise_on_error:
            raise
        if exc.errno == errno.ESTALE:
            return "missing", None, f"stale file handle for {LOCK_INFO_FILE_NAME}"
        return "error", None, f"cannot open {LOCK_INFO_FILE_NAME}: {exc}"
    try:
        st = os.fstat(rec_fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_OWNER_BYTES:
            return "error", None, f"invalid {LOCK_INFO_FILE_NAME}"
        raw = bytearray()
        while len(raw) <= _MAX_OWNER_BYTES and (chunk := os.read(rec_fd, 65_536)):
            raw.extend(chunk)
        if len(raw) > _MAX_OWNER_BYTES:
            return "error", None, f"{LOCK_INFO_FILE_NAME} exceeds max size"
    except OSError as exc:
        if raise_on_error:
            raise
        tag: Literal["missing", "error"] = "missing" if exc.errno == errno.ESTALE else "error"
        return tag, None, f"cannot read {LOCK_INFO_FILE_NAME}: {exc}"
    finally:
        os.close(rec_fd)
    info, parse_detail = _parse_lock_info_with_detail(bytes(raw))
    return ("ok", info, "") if info is not None else ("error", None, parse_detail)


def _inspect_lock_path(lock_path: Path, *, raise_on_error: bool = False) -> _LockInspection:
    if _PINNED_DIR_HANDLES:
        try:
            dir_fd = _open_dir_nofollow(lock_path)
        except FileNotFoundError:
            return _LockInspection(kind="absent")
        except NotADirectoryError:
            return _LockInspection(kind="not_a_dir", detail="lock path is not a directory")
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return _LockInspection(kind="not_a_dir", detail="lock path is a symlink")
            if raise_on_error:
                raise
            if exc.errno == errno.ESTALE:
                return _LockInspection(kind="absent")
            return _LockInspection(kind="unexpected", detail=str(exc))
        try:
            fst = os.fstat(dir_fd)
            try:
                status, info, detail = _read_lock_info_fd(dir_fd, raise_on_error=raise_on_error)
            except OSError:
                if not _dir_handle_matches_live_path(
                    lock_path, dir_fd, fst, raise_on_error=raise_on_error
                ):
                    return _LockInspection(kind="absent")
                raise
            if not _dir_handle_matches_live_path(
                lock_path, dir_fd, fst, raise_on_error=raise_on_error
            ):
                return _LockInspection(kind="absent")
            if status != "ok" or info is None:
                return _LockInspection(
                    "unexpected", fst.st_dev, fst.st_ino, fst.st_mtime, detail=detail
                )
            return _LockInspection("valid", fst.st_dev, fst.st_ino, fst.st_mtime, info=info)
        except FileNotFoundError:
            return _LockInspection(kind="absent")
        except OSError as exc:
            if raise_on_error:
                raise
            if exc.errno == errno.ESTALE:
                return _LockInspection(kind="absent")
            return _LockInspection(kind="unexpected", detail=str(exc))
        finally:
            os.close(dir_fd)

    try:  # pragma: no cover -- Windows fallback
        st = os.lstat(lock_path)
    except FileNotFoundError:
        return _LockInspection(kind="absent")
    except OSError as exc:
        if raise_on_error:
            raise
        return _LockInspection(kind="unexpected", detail=str(exc))
    if _is_symlink_or_reparse_point(st):
        return _LockInspection(kind="not_a_dir", detail="lock path is a symlink or reparse point")
    if not stat.S_ISDIR(st.st_mode):
        return _LockInspection(kind="not_a_dir", detail="lock path is not a directory")

    def _still_same_dir() -> bool:
        try:
            live = os.lstat(lock_path)
        except FileNotFoundError:
            return False
        except OSError:
            if raise_on_error:
                raise
            return False
        if _is_symlink_or_reparse_point(live) or not stat.S_ISDIR(live.st_mode):
            return False
        return st.st_ino == 0 or (live.st_dev, live.st_ino) == (st.st_dev, st.st_ino)

    bad: Callable[[str], _LockInspection] = lambda m: _LockInspection(
        "unexpected", st.st_dev, st.st_ino, st.st_mtime, detail=m
    )
    rec_path = lock_path / LOCK_INFO_FILE_NAME
    try:
        rst = os.lstat(rec_path)
        if (
            _is_symlink_or_reparse_point(rst)
            or not stat.S_ISREG(rst.st_mode)
            or rst.st_size > _MAX_OWNER_BYTES
        ):
            if not _still_same_dir():
                return _LockInspection(kind="absent")
            return bad(f"invalid {LOCK_INFO_FILE_NAME}")
        with rec_path.open("rb") as fh:
            raw = fh.read(_MAX_OWNER_BYTES + 1)
        if len(raw) > _MAX_OWNER_BYTES:
            if not _still_same_dir():
                return _LockInspection(kind="absent")
            return bad(f"{LOCK_INFO_FILE_NAME} exceeds max size")
        info, parse_detail = _parse_lock_info_with_detail(raw)
        if not _still_same_dir():
            return _LockInspection(kind="absent")
    except FileNotFoundError:
        if not _still_same_dir():
            return _LockInspection(kind="absent")
        return bad(f"lock directory is missing {LOCK_INFO_FILE_NAME}")
    except OSError as exc:
        if not _still_same_dir():
            return _LockInspection(kind="absent")
        if exc.errno in {errno.ELOOP, errno.ENOTDIR, errno.EISDIR}:
            return bad(f"invalid {LOCK_INFO_FILE_NAME}")
        if raise_on_error:
            raise
        return bad(str(exc))
    return (
        _LockInspection("valid", st.st_dev, st.st_ino, st.st_mtime, info=info)
        if info
        else bad(parse_detail)
    )


def _quarantine_dead_lock(
    lock_path: Path, inspection: _LockInspection, *, deadline: float | None = None
) -> bool:
    if (token := inspection.safe_token) is None:
        return False
    guard_path = _publish_reclaim_guard(lock_path, token)
    if guard_path is None:
        return False
    tombstone = _locktmp_dir(lock_path) / f"stale-{token}"
    effective_deadline = time.monotonic() + _WIN_RETRY_S if deadline is None else deadline
    try:
        while True:
            try:
                cur_insp = _inspect_lock_path(lock_path, raise_on_error=True)
                if cur_insp.kind == "absent":
                    return True
                if cur_insp.kind != "valid" or cur_insp.safe_token != token:
                    return False
                if inspection.ino != 0 and (cur_insp.dev, cur_insp.ino) != (
                    inspection.dev,
                    inspection.ino,
                ):
                    return False
                # Refresh mtime BEFORE renaming so stale-<token> is never visible with an
                # expired mtime (which a concurrent acquirer's sidecar pruner could delete).
                refresh = _refresh_verified_dead_dir_mtime(lock_path, cur_insp, raise_on_error=True)
                if refresh == "absent":
                    return True
                if refresh != "ok":
                    return False
                os.rename(lock_path, tombstone)
            except FileNotFoundError:
                return True
            except PermissionError as exc:
                if (
                    sys.platform != "win32"
                    or (remaining := effective_deadline - time.monotonic()) <= 0
                ):
                    log.debug(
                        "Could not quarantine dead lock %s -> %s: %s", lock_path, tombstone, exc
                    )
                    return False
                time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                continue
            except FileExistsError:
                return False
            except OSError as exc:
                log.debug("Could not quarantine dead lock %s -> %s: %s", lock_path, tombstone, exc)
                return False
            _touch_dir_nofollow(tombstone)
            return True
    finally:
        _unlink_reclaim_guard(guard_path)
        _try_remove_empty_locktmp(lock_path)


def _format_timeout_message(
    lock_path: Path, timeout: float, insp: _LockInspection, now_s: float
) -> str:
    if insp.kind in {"unexpected", "not_a_dir"}:
        detail = insp.detail or "unexpected lock path state"
    elif insp.kind == "valid" and insp.info is not None:
        o = insp.owner or {}
        detail = (
            f"held by pid={o.get('pid', '?')} host={o.get('host', '?')} "
            f"token={insp.info.get('token', '?')} age={max(0.0, now_s - insp.mtime):.1f}s"
        )
    else:
        detail = "contended by another process"
    return (
        f"could not acquire lock {lock_path} within {timeout:g}s "
        f"({detail}; inspect the lock directory and confirm the holder "
        f"process is no longer active before removing it)"
    )


def acquire_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_S,
    poll_interval: float = DEFAULT_LOCK_POLL_INTERVAL_S,
    reclaim_dead: bool = True,
) -> MkdirLock:
    """
    Acquire an exclusive directory lock at `lock_path` and return a bound `MkdirLock`.

    Auto-creates missing parent directories (`mkdir(parents=True, exist_ok=True)`),
    stages `.<name>.locktmp/stage-<id>/lock_info.json` (with `acquired_at` stamped at
    staging time), publishes it to `lock_path` in one atomic `os.rename()` syscall,
    refreshes `lock_path`'s mtime on commit, and removes `.<name>.locktmp/` when
    empty.

    Example:

    ```python
    lock = acquire_mkdir_lock("/shared/data/index.lock", timeout=15.0)
    try:
        rebuild_index()
    finally:
        lock.release()
    ```

    Args:
        lock_path: Target directory path representing the mutex. Must have a
            valid final path component (not empty, `.`, or `..`). Missing parent
            directories are created automatically.
        timeout: Maximum seconds to wait before raising `LockTimeoutError`.
            Must be finite and non-negative.
        poll_interval: Seconds to sleep between contention retries. Must be
            finite and non-negative.
        reclaim_dead: When `True` (default), automatically quarantine locks
            strictly proven dead on the local `(host, boot_id, pidns, pid)`
            scope. Pass `False` for operator-only fail-closed mode.

    Returns:
        A token- and inode-bound `MkdirLock` handle whose `.release()` method
        safely releases only this acquisition.

    Raises:
        ValueError: If `lock_path` has an invalid name or `timeout` /
            `poll_interval` is non-finite or negative.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is an existing
            symlink, NTFS junction/reparse point, or regular file.
        LockTimeoutError: If the lock remains contended or unexpected past `timeout`.
        OSError: On unrecoverable filesystem errors (e.g., `EACCES`, `EROFS`,
            `ENOSPC`, `ENAMETOOLONG`).

    See Also:
        https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
        for design rationale and the `mkdir_lock/v1.0` format and protocol
        specification.
    """
    path = _validate_lock_path(lock_path)
    _validate_timing(timeout, poll_interval)
    path.parent.mkdir(parents=True, exist_ok=True)
    retention_s = max(LOCK_QUARANTINE_RETENTION_S, timeout + LOCK_QUARANTINE_RETENTION_S)
    deadline = time.monotonic() + timeout
    token = _new_lock_token()
    stage_dir: Path | None
    stage_stat: os.stat_result | None
    stage_dir, stage_stat = _prepare_stage_dir(path, token)
    stage_consumed = False
    rename_attempted = False
    post_deadline_quarantine_retries = 0
    last_refresh_mono = time.monotonic()
    last_prune_mono: float | None = None

    def _timeout_err(insp: _LockInspection) -> LockTimeoutError:
        return LockTimeoutError(_format_timeout_message(path, timeout, insp, _probe_fs_now(path)))

    def _finish(dev: int, ino: int) -> MkdirLock:
        nonlocal stage_consumed, rename_attempted
        stage_consumed = True
        lease = MkdirLock(lock_path=path, token=token, dev=dev, ino=ino)
        try:
            _touch_dir_nofollow(path)
            _prune_expired_sidecars(path, retention_s)
            _try_remove_empty_locktmp(path)
        except BaseException:
            rename_attempted = False
            with contextlib.suppress(OSError):
                lease.release()
            raise
        rename_attempted = False
        return lease

    try:
        while True:
            if stage_dir is None or stage_stat is None:
                token = _new_lock_token()
                stage_dir, stage_stat = _prepare_stage_dir(path, token)
                last_refresh_mono = time.monotonic()
            elif (time.monotonic() - last_refresh_mono) >= _STAGE_REFRESH_INTERVAL_S:
                if not _touch_dir_nofollow(stage_dir):
                    stage_dir = None
                    stage_stat = None
                    rename_attempted = False
                    continue
                last_refresh_mono = time.monotonic()

            try:
                rename_attempted = True
                _retry_win_permission(
                    functools.partial(os.rename, stage_dir, path), deadline=deadline
                )
            except FileNotFoundError:
                if stage_dir.exists():
                    rename_attempted = False
                    raise
                # Lost NFSv3 RENAME reply recovery: check whether our rename committed.
                insp = _inspect_lock_path(path, raise_on_error=True)
                if (
                    insp.kind == "valid"
                    and insp.info is not None
                    and insp.info.get("token") == token
                    and (
                        stage_stat.st_ino == 0
                        or (insp.dev, insp.ino) == (stage_stat.st_dev, stage_stat.st_ino)
                    )
                ):
                    return _finish(insp.dev, insp.ino)
                # Stage dir was detached/pruned while paused; confirm not committed and rebuild.
                rename_attempted = False
                stage_dir = None
                stage_stat = None
                if time.monotonic() >= deadline:
                    raise _timeout_err(insp) from None
                continue
            except PermissionError as exc:
                if sys.platform == "win32":
                    insp = _inspect_lock_path(path)
                    if insp.kind == "not_a_dir":
                        raise NotADirectoryError(f"{insp.detail}: {path}") from exc
                    msg = (
                        f"could not acquire lock {path} within {timeout:g}s "
                        f"(transient permission error: {exc})"
                    )
                    raise LockTimeoutError(msg) from exc
                raise
            except NotADirectoryError:
                raise
            except OSError as exc:
                if isinstance(exc, FileExistsError) or exc.errno in {
                    errno.ENOTEMPTY,
                    errno.EEXIST,
                }:
                    rename_attempted = False
                else:
                    # Leave rename_attempted=True so outer BaseException cleanup reconciles
                    # ambiguous post-rename errors (e.g. EIO) against our exact (token, dev, ino).
                    raise
            else:
                return _finish(stage_stat.st_dev, stage_stat.st_ino)

            insp = _inspect_lock_path(path)
            if insp.kind == "absent":
                if time.monotonic() >= deadline:
                    raise _timeout_err(insp) from None
                continue
            if insp.kind == "not_a_dir":
                raise NotADirectoryError(f"{insp.detail}: {path}")
            if insp.kind == "unexpected":
                log.debug("Refusing to reclaim lock path %s: %s", path, insp.detail)
            elif (
                reclaim_dead
                and insp.owner is not None
                and _probe_owner_liveness(insp.owner) is False
            ):
                quarantined = _quarantine_dead_lock(path, insp, deadline=deadline)
                if not quarantined:
                    now = time.monotonic()
                    if (
                        last_prune_mono is None
                        or (now - last_prune_mono) >= _CONTENTION_PRUNE_INTERVAL_S
                    ):
                        pruned_any = _prune_expired_sidecars(
                            path,
                            retention_s,
                            exclude_names=frozenset({stage_dir.name}),
                        )
                        last_prune_mono = now
                        if pruned_any:
                            quarantined = _quarantine_dead_lock(path, insp, deadline=deadline)
                if quarantined:
                    if time.monotonic() < deadline:
                        continue
                    if post_deadline_quarantine_retries < 1:
                        post_deadline_quarantine_retries += 1
                        continue

            if time.monotonic() >= deadline:
                raise _timeout_err(insp) from None
            remaining = deadline - time.monotonic()
            if remaining > 0 and poll_interval > 0:
                time.sleep(min(poll_interval, remaining))
    except BaseException:
        if rename_attempted and stage_stat is not None:
            with contextlib.suppress(OSError):
                release_mkdir_lock(
                    path,
                    token=token,
                    expected_dev=stage_stat.st_dev if stage_stat.st_ino != 0 else None,
                    expected_ino=stage_stat.st_ino if stage_stat.st_ino != 0 else None,
                )
        raise
    finally:
        if not stage_consumed and stage_dir is not None:
            with contextlib.suppress(OSError):
                _remove_flat_dir(stage_dir)
            _try_remove_empty_locktmp(path)


def _check_release_inspection(
    path: Path,
    insp: _LockInspection,
    *,
    token: str | None,
    expected_dev: int | None,
    expected_ino: int | None,
) -> bool:
    if insp.kind == "absent":
        return False
    if insp.kind == "not_a_dir":
        raise NotADirectoryError(f"refusing to release lock path {path}: {insp.detail}")
    if insp.kind == "unexpected":
        if (
            expected_dev is not None
            and expected_ino is not None
            and insp.ino != 0
            and (insp.dev, insp.ino) != (expected_dev, expected_ino)
        ):
            return False
        raise OSError(f"refusing to release lock path {path}: {insp.detail}")
    if (
        expected_dev is not None
        and expected_ino is not None
        and (insp.dev, insp.ino) != (expected_dev, expected_ino)
    ):
        return False
    if token is not None and (insp.info is None or insp.info.get("token") != token):
        return False
    return True


def release_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    token: str | None = None,
    expected_dev: int | None = None,
    expected_ino: int | None = None,
) -> bool:
    """
    Release `lock_path` via guarded, token- and inode-verified atomic rename and cleanup.

    Every release—whether from the owning process or another process—publishes a
    `guard-<id>` hazard pointer inside `.<name>.locktmp/` before its final identity
    check, refreshes `lock_path`'s mtime, renames atomically into the deterministic
    tombstone `.<name>.locktmp/stale-<token>`, immediately detaches and removes the
    tombstone via `clean-<id>` when no other guard protects that token, and removes
    `.<name>.locktmp/` if empty. Normal uncontended releases leave zero files or
    directories on disk while preventing delayed cross-process releases from
    displacing a successor.

    Args:
        lock_path: Directory lock path to release.
        token: Optional owner token to require before releasing.
        expected_dev: Optional device ID captured at acquisition time.
        expected_ino: Optional inode number captured at acquisition time.

    Returns:
        `True` if this call detached `lock_path`; `False` if `lock_path` was
        already absent, displaced by a different owner/inode, or concurrently
        released/quarantined.

    Raises:
        ValueError: If `lock_path` has an invalid name.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is a symlink,
            reparse point, or non-directory.
        OSError: On filesystem I/O failures (e.g., `EIO`, `EACCES`, `EROFS`, `ESTALE`)
            or a same-inode directory with missing/corrupt `lock_info.json`.

    See Also:
        https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
        for design rationale and the `mkdir_lock/v1.0` format and protocol
        specification.
    """
    path = _validate_lock_path(lock_path)
    with _serialize_in_process_release(path):
        effective_deadline = time.monotonic() + _WIN_RETRY_S
        insp = _retry_win_permission(
            functools.partial(_inspect_lock_path, path, raise_on_error=True),
            deadline=effective_deadline,
        )
        if not _check_release_inspection(
            path,
            insp,
            token=token,
            expected_dev=expected_dev,
            expected_ino=expected_ino,
        ):
            return False
        target_token = insp.safe_token
        if target_token is None:
            return False
        bound_token = token if token is not None else target_token
        bound_dev = expected_dev if expected_dev is not None else insp.dev
        bound_ino = expected_ino if expected_ino is not None else insp.ino

        guard_path = _publish_reclaim_guard(path, target_token, raise_on_error=True)
        assert guard_path is not None
        locktmp = _locktmp_dir(path)
        tombstone = locktmp / f"stale-{target_token}"
        try:
            while True:
                try:
                    cur_insp = _inspect_lock_path(path, raise_on_error=True)
                    if not _check_release_inspection(
                        path,
                        cur_insp,
                        token=bound_token,
                        expected_dev=bound_dev if bound_ino != 0 else expected_dev,
                        expected_ino=bound_ino if bound_ino != 0 else expected_ino,
                    ):
                        return False
                    refresh = _refresh_verified_dead_dir_mtime(path, cur_insp, raise_on_error=True)
                    if refresh != "ok":
                        return False
                    os.rename(path, tombstone)
                except FileNotFoundError:
                    return False
                except PermissionError:
                    if (
                        sys.platform != "win32"
                        or (remaining := effective_deadline - time.monotonic()) <= 0
                    ):
                        raise
                    time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                    continue
                except OSError as exc:
                    if not isinstance(exc, FileExistsError) and exc.errno not in {
                        errno.ENOTEMPTY,
                        errno.EEXIST,
                    }:
                        raise
                    post_insp = _inspect_lock_path(path, raise_on_error=True)
                    still_same = (
                        post_insp.kind == "valid"
                        and post_insp.safe_token == bound_token
                        and (
                            bound_ino == 0
                            or (post_insp.dev, post_insp.ino) == (bound_dev, bound_ino)
                        )
                    )
                    if not still_same:
                        return False
                    raise
                break

            _touch_dir_nofollow(tombstone)
            # While still holding our guard, remove the tombstone immediately if no other
            # active or unreadable guard protects this token; otherwise retain it so delayed
            # concurrent releasers or reclaimers collide atomically on stale-<token>.
            block_all, blocked_tokens = _scan_reclaim_guards(
                path, exclude_names=frozenset({guard_path.name}), prune_dead=False
            )
            if not block_all and target_token not in blocked_tokens:
                cleanup_path = locktmp / f"clean-{_new_lock_token()}"
                try:
                    _retry_win_permission(functools.partial(os.rename, tombstone, cleanup_path))
                    _remove_flat_dir(cleanup_path)
                except FileNotFoundError:
                    pass
                except OSError:
                    log.warning(
                        "Failed to remove detached lock directory %s", tombstone, exc_info=True
                    )
            return True
        finally:
            _unlink_reclaim_guard(guard_path)
            _try_remove_empty_locktmp(path)


@contextlib.contextmanager
def mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_S,
    poll_interval: float = DEFAULT_LOCK_POLL_INTERVAL_S,
    reclaim_dead: bool = True,
) -> Generator[None, None, None]:
    """
    Hold an exclusive advisory directory lock at `lock_path`.

    Auto-creates missing parent directories (`mkdir(parents=True, exist_ok=True)`),
    works consistently across local filesystems, NFSv3/v4, and SMB, and pairs
    cleanly with `atomic_write_text()` / `atomic_output_file()` for serialized
    read-modify-write updates.

    Example:

    ```python
    with mkdir_lock("/shared/state.lock", timeout=10.0):
        data = read_state()
        atomic_write_text("/shared/state.json", next_state(data), make_parents=True)
    ```

    Args:
        lock_path: Target directory path representing the mutex. Missing parent
            directories are created automatically.
        timeout: Maximum seconds to wait before raising `LockTimeoutError`.
        poll_interval: Seconds to sleep between contention retries.
        reclaim_dead: Whether to automatically quarantine proven-dead local
            owners (default `True`). Pass `False` to fail closed without
            reclaiming crashed locks.

    Raises:
        ValueError: On invalid `lock_path`, `timeout`, or `poll_interval`.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is an existing
            symlink, NTFS junction/reparse point, or regular file.
        LockTimeoutError: If acquisition times out.
        OSError: On unrecoverable filesystem errors during acquisition, or
            during teardown release after a normal (non-raising) exit from the
            `with` block (so a stranded lock is never silently hidden). When the
            body itself raises an exception, any secondary `OSError` during
            teardown release is logged as a warning and suppressed so the body
            exception is preserved. Callers that need to retry a failed release
            without risking releasing a successor should use the split
            `acquire_mkdir_lock()` / `lock.release()` API, which binds
            `(token, dev, ino)` to the `MkdirLock` handle.

    See Also:
        https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
        for design rationale and the `mkdir_lock/v1.0` format and protocol
        specification.
    """
    lease = acquire_mkdir_lock(
        lock_path, timeout=timeout, poll_interval=poll_interval, reclaim_dead=reclaim_dead
    )
    body_failed = False
    try:
        yield
    except BaseException:
        body_failed = True
        raise
    finally:
        try:
            lease.release()
        except OSError as exc:
            if not body_failed:
                raise
            log.warning(
                "Failed to release directory lock %s after body exception: %s",
                lease.lock_path,
                exc,
                exc_info=True,
            )
