"""
Zero-dependency, cross-platform advisory directory mutex (`mkdir_lock/v1.0`).

`mkdir_lock()` (or `acquire_mkdir_lock()` with `MkdirLock.release()`) holds an exclusive
lock at a directory path without OS advisory locks (`flock`/`fcntl`/`LockFileEx`), so it
behaves the same on local filesystems and is designed for NFSv3/v4 and SMB mounts, where
those locks can degrade to host-local or wedge. Acquirers stage
`.<name>.locktmp/stage-<id>/lock_info.json` and publish it to `lock_path` with one
atomic `os.rename()`; releases and dead-owner reclaims move the lock aside into a
`stale-<token>` tombstone first. Locks held by a process proven dead on this machine
(host name and machine id) and in this PID namespace, in this boot or an earlier one, are
reclaimed (`reclaim_dead=True`); anything live, remote, or ambiguous fails closed, given
that machine ids are unique among the machines sharing the directory. On Linux an earlier
boot is proven only in the initial PID namespace: containers often share their image's
machine id and host name, so by default a container never reclaims a lock across a reboot
or a restart. An optional instance id (`instance_id=` or `STRIF_LOCK_INSTANCE_ID`) lifts
that limit for its own holders, within the contract below.

Contract in brief (details in the reference below):

- Every process sharing a lock runs as the same user, or shares a group with umask `002`
  on a setgid, non-sticky parent directory.
- Machines sharing a lock directory have unique machine ids (`/etc/machine-id`, the macOS
  hardware UUID, or the Windows `MachineGuid`; only a keyed hash is recorded), or pass
  `reclaim_dead=False`, which acts on no liveness inference. Processes that share a PID
  namespace but read different machine ids never reclaim each other's locks.
- An instance id asserts that any holder recorded under it outside this process's boot and
  PID namespace has exited, so something other than this lock must guarantee at most one
  live run per id; otherwise a live lock can be taken. The contract:
  https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md#instance-ids
- The lock belongs to the acquiring process: it is not reentrant, and a forked child
  neither holds nor releases it.
- The parent directory must exist unless `make_parents=True`.
- The library exclusively owns `lock_path`, `<lock_path>/lock_info.json`, and
  `.<name>.locktmp/`; never create, edit, or delete entries there by hand. Operators
  release a stuck lock with `release_mkdir_lock(lock_path, token=...)`.
- Not for object-store FUSE mounts (`gcsfuse`, `s3fs`), which lack atomic directory
  rename.

Design rationale, the format and protocol specification, semantics and limits, and what
has been verified live:
    https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
"""

from __future__ import annotations

import contextlib
import errno
import functools
import hashlib
import hmac
import json
import logging
import math
import os
import platform
import random
import re
import secrets
import stat
import struct
import sys
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypeVar, cast

__all__ = (
    "DEFAULT_LOCK_TIMEOUT_S",
    "DEFAULT_LOCK_POLL_INTERVAL_S",
    "LOCK_INFO_FILE_NAME",
    "LOCK_FORMAT_VERSION",
    "LOCK_INSTANCE_ID_ENV",
    "LockLostError",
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

_QUARANTINE_RETENTION_S = 300.0
"""Minimum seconds to retain quarantined `stale-<token>` tombstones before pruning."""

LOCK_INFO_FILE_NAME = "lock_info.json"
"""Filename of the exclusive JSON lock info record stored inside a held lock directory."""

LOCK_FORMAT_VERSION = "mkdir_lock/v1.0"
"""Self-identifying wire format version for `lock_info.json` and `guard-*` records (Spec v1.0)."""

LOCK_INSTANCE_ID_ENV = "STRIF_LOCK_INSTANCE_ID"
"""
Environment variable read for the instance id when a lock call passes `instance_id=None`
(unset or empty: no instance id). Read the contract before setting it:
https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md#instance-ids
"""

_LOCK_FORMAT_MAJOR = 1
_LOCK_FORMAT_RE = re.compile(r"^mkdir_lock/v([1-9][0-9]{0,8})\.([0-9]{1,9})$")
_MAX_TEXT_FIELD_CHARS = 255
# Code points that text fields and lock names may not contain, fixed so that the answer
# never depends on the interpreter's Unicode database: C0 controls, DEL and C1 controls,
# surrogates, the line and paragraph separators, and the bidirectional formatting controls.
_FORBIDDEN_TEXT_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)
_OWNER_KEYS = frozenset(
    {
        "pid",
        "host",
        "machine_id",
        "boot_id",
        "pidns",
        "timens",
        "instance_id",
        "create_time",
        "start_ticks",
    }
)
_LOCKTMP_SUFFIX = ".locktmp"
# Case-insensitive volumes treat `.x.LOCKTMP` as `.x.locktmp`, so the reserved suffix is
# matched after folding case: ASCII letters, plus U+212A KELVIN SIGN, the one other code
# point whose Unicode case folding lands in `.locktmp`. A fixed table, so the answer never
# depends on the interpreter's Unicode database.
_LOCKTMP_CASE_FOLD = str.maketrans(
    {**{chr(cp): chr(cp + 32) for cp in range(ord("A"), ord("Z") + 1)}, "\u212a": "k"}
)
_LOCKTMP_RACE_RETRIES = 64
_LOCKTMP_RACE_ERRNOS = frozenset({errno.ENOENT, errno.EINVAL, errno.ESTALE})
_STAGE_REFRESH_INTERVAL_S = _QUARANTINE_RETENTION_S / 4.0
_CONTENTION_PRUNE_INTERVAL_S = 1.0
_WIN_RETRY_S = 1.0
_WIN_RETRY_POLL_S = 0.01
_MAX_OWNER_BYTES = 65_536

_BASE36_CHARS = "0123456789abcdefghijklmnopqrstuvwxyz"
_TOKEN_RAND_BITS = 96
_GENERATED_TOKEN_PAT = r"[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-z]{1,24}"
_GENERATED_TOKEN_RE = re.compile(rf"^{_GENERATED_TOKEN_PAT}$")
_STAGE_ENTRY_RE = re.compile(rf"^stage-({_GENERATED_TOKEN_PAT})$")
_STALE_ENTRY_RE = re.compile(rf"^stale-({_GENERATED_TOKEN_PAT})$")
_CLEAN_ENTRY_RE = re.compile(rf"^clean-({_GENERATED_TOKEN_PAT})$")
_GUARD_ENTRY_RE = re.compile(rf"^guard-({_GENERATED_TOKEN_PAT})$")
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

# Reentrant, so a signal handler or finalizer that releases a lock while its own thread is
# already inside `release()` for the same path proceeds as one more concurrent releaser
# (which the guard and tombstone rules handle) instead of deadlocking with the lock held.
_release_locks_guard = threading.RLock()
_RELEASE_LOCKS: dict[str, tuple[threading.RLock, int]] = {}


def _reset_release_locks_after_fork() -> None:
    """
    Give a forked child fresh in-process release locks. A lock that another thread held
    at `fork()` time would otherwise stay held forever in the child.
    """
    global _release_locks_guard
    _release_locks_guard = threading.RLock()
    _RELEASE_LOCKS.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_release_locks_after_fork)

_CROSS_USER_HINT = (
    "every process sharing a lock must run as the same user, or share a group with "
    "umask 002 on a setgid, non-sticky parent directory"
)
_REFERENCE_URL = "https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md"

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
# An exact boot id is the kernel's own text (rule 6.2): a UUID in the hyphenated 8-4-4-4-12
# form, in lower case on Linux (`/proc/sys/kernel/random/boot_id`) and in upper case on macOS
# (`kern.bootsessionuuid`). The same boot written any other way is not exact.
_LINUX_BOOT_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_MACOS_BOOT_ID_RE = re.compile(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}")
# Node names that unrelated machines share: the localhost names, and `(none)`, the name the
# Linux kernel reports until something sets one (`DEFAULT_HOSTNAME` in `init/Kconfig`).
_GENERIC_HOST_NAMES = frozenset(
    {"localhost", "localhost.localdomain", "localhost6", "localhost6.localdomain6", "(none)"}
)
_MAX_POSIX_PID = 0x7FFF_FFFF
_MAX_WIN_PID = 0xFFFF_FFFF
# The initial PID namespace as `readlink("/proc/self/ns/pid")` names it. The kernel fixes its
# inode number as `PROC_PID_INIT_INO` (0xEFFFFFFC, `include/linux/proc_ns.h`), and current
# kernels also export it to user space as `PID_NS_INIT_INO` in `linux/nsfs.h`. Every other
# PID namespace is numbered when it is created, from numbers the kernel recycles.
_INITIAL_PIDNS = f"pid:[{0xEFFFFFFC}]"

# Machine identity: the recorded `machine_id` is an application-specific keyed hash of the
# platform's machine identifier, never the identifier itself, which machine-id(5) asks to
# keep confidential. It is modeled on systemd's sd_id128_get_machine_app_specific but is
# not equal to it: systemd keys the HMAC with the 16 bytes the id encodes and sets UUID
# version bits, while this keys it with the identifier's text as read and sets none.
_MACHINE_ID_HMAC_MESSAGE = b"strif.mkdir_lock/v1.0 machine_id"
_MACHINE_ID_HEX_CHARS = 32
_LINUX_MACHINE_ID_PATHS = ("/etc/machine-id", "/var/lib/dbus/machine-id")
_LINUX_MACHINE_ID_RE = re.compile(rb"^[0-9a-f]{32}$")
_WIN_MACHINE_GUID_KEY = r"SOFTWARE\Microsoft\Cryptography"

# macOS proc_pidinfo(PROC_PIDTBSDINFO=3) fills a 136-byte struct proc_bsdinfo
# on both arm64 and x86_64: pbi_status @ 4 (uint32, SZOMB=5),
# pbi_start_tvsec @ 120 (uint64), pbi_start_tvusec @ 128 (uint64).
_MACOS_PROC_PIDTBSDINFO = 3
_MACOS_PROC_BSDINFO_SIZE = 136
_MACOS_SZOMB = 5

# Windows OpenProcess / GetExitCodeProcess / FlushFileBuffers / FILETIME constants.
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_ERROR_INVALID_FUNCTION = 1
_WIN_ERROR_ACCESS_DENIED = 5
_WIN_ERROR_NOT_SUPPORTED = 50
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
        k32.FlushFileBuffers.argtypes = [ct.c_void_p]
        k32.FlushFileBuffers.restype = ct.c_int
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


def _platform_machine_id() -> bytes | None:
    """
    Return this machine's platform identifier as read, with surrounding whitespace
    stripped, or `None` if it cannot be read: `/etc/machine-id` (else
    `/var/lib/dbus/machine-id`) on Linux, the hardware UUID (`IOPlatformUUID`, from
    `gethostuuid()`) as an uppercase hyphenated UUID on macOS, and the `MachineGuid`
    registry value on Windows. These bytes are only ever used as an HMAC key.
    """
    if sys.platform.startswith("linux"):
        for raw_path in _LINUX_MACHINE_ID_PATHS:
            with contextlib.suppress(OSError):
                value = Path(raw_path).read_bytes().strip()
                # Skip an uninitialized ("uninitialized", empty, or all-zero) machine id.
                if _LINUX_MACHINE_ID_RE.fullmatch(value) and value.strip(b"0"):
                    return value
        return None
    if sys.platform == "darwin":
        ct = _import_ctypes()
        libc = _macos_libc()
        if ct is None or libc is None:
            return None
        uuid_buf = ct.create_string_buffer(16)
        wait = (ct.c_long * 2)(1, 0)  # struct timespec: wait at most one second
        with contextlib.suppress(AttributeError, OSError):
            if libc.gethostuuid(uuid_buf, wait) == 0 and any(uuid_buf.raw):
                h = uuid_buf.raw.hex().upper()
                return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}".encode("ascii")
        return None
    if sys.platform == "win32":
        with contextlib.suppress(ImportError, OSError):
            import winreg

            access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _WIN_MACHINE_GUID_KEY, 0, access) as key:
                value, _kind = winreg.QueryValueEx(key, "MachineGuid")
            if isinstance(value, str) and (stripped := value.strip()):
                return stripped.encode("utf-8")
    return None


def _hash_machine_id(platform_id: bytes) -> str:
    """
    The recorded `machine_id`: the first 32 hex digits of HMAC-SHA256 keyed by the
    platform identifier over `strif.mkdir_lock/v1.0 machine_id`.
    """
    digest = hmac.digest(platform_id, _MACHINE_ID_HMAC_MESSAGE, hashlib.sha256)
    return digest.hex()[:_MACHINE_ID_HEX_CHARS]


@functools.lru_cache(maxsize=1)
def _local_machine_id() -> str | None:
    """Return this machine's recorded `machine_id`, or `None` if it cannot be read."""
    platform_id = _platform_machine_id()
    return _hash_machine_id(platform_id) if platform_id else None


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


def _is_exact_boot_id(value: str) -> bool:
    """
    Return `True` if `value` is a boot id in the form this platform's kernel reports it:
    a lower-case hyphenated UUID on Linux, an upper-case one on macOS. A `boot:<seconds>`
    fallback, or the same UUID in another letter case, without hyphens, or with a prefix,
    is not exact. Windows has no exact boot id.
    """
    if sys.platform.startswith("linux"):
        return _LINUX_BOOT_ID_RE.fullmatch(value) is not None
    if sys.platform == "darwin":
        return _MACOS_BOOT_ID_RE.fullmatch(value) is not None
    return False


def _is_earlier_boot_of_this_machine(
    host: str, machine_id: str | None, pidns: str | None, recorded: str, current: str
) -> bool:
    """
    Return `True` if a record with this host's name, machine id, and PID namespace was
    written in an earlier boot of this machine, so its owner cannot still be running.

    The host name must be non-empty and the machine id known: a host name alone does not
    identify a machine. Both boot ids must be exact kernel boot ids in this platform's
    canonical form (`_is_exact_boot_id`), not `boot:<seconds>` fallbacks, which a clock
    step can change without a reboot, and not the same boot written another way, which
    would make a live owner look dead. Generic host names (`localhost` and its variants,
    and the kernel's default `(none)`) never qualify, as images cloned with a baked
    machine id often keep them too.

    On Linux the PID namespace must be the initial one, which has the same fixed number in
    every boot. Any other namespace is numbered when it is created, from numbers the kernel
    recycles, so an equal number on another boot or another host is a coincidence.
    Containers built from one image share a machine id and often a host name, so this
    proof is never taken from a container's namespace.
    """
    if not host or machine_id is None or host.lower() in _GENERIC_HOST_NAMES:
        return False
    if sys.platform.startswith("linux") and pidns != _INITIAL_PIDNS:
        return False
    if not (_is_exact_boot_id(recorded) and _is_exact_boot_id(current)):
        return False
    return recorded != current


def _procfs_is_own_pidns() -> bool:
    """
    Return `True` if `/proc` was mounted from this process's own PID namespace, so that
    `/proc/<pid>` uses the same PID numbers as `os.getpid()` and `os.kill()`.

    After `unshare --pid --fork` without `--mount-proc`, or under a bind-mounted host
    `/proc`, procfs numbers processes in another namespace and `/proc/<pid>/stat`
    describes an unrelated process. `NStgid:` in `/proc/self/status` lists this process's
    PID in every namespace from the procfs's own down to ours, so a single entry equal to
    our PID means procfs is ours. Kernels without `NStgid` fall back to `/proc/self`.
    """
    pid = os.getpid()
    try:
        fd = os.open("/proc/self/status", os.O_RDONLY | _O_CLOEXEC)
        try:
            status = os.read(fd, 1 << 16).decode("utf-8", errors="replace")
        finally:
            os.close(fd)
        own = _nstgid_names_only(status, pid)
        return own if own is not None else os.readlink("/proc/self") == str(pid)
    except OSError:
        return False


def _nstgid_names_only(status: str, pid: int) -> bool | None:
    """
    Return whether the `NStgid:` line of a `/proc/self/status` text lists exactly `pid`
    (procfs belongs to our own PID namespace), or `None` if the line is missing.
    """
    for line in status.splitlines():
        if line.startswith("NStgid:"):
            return line.split()[1:] == [str(pid)]
    return None


def _local_pidns(*, procfs_known_own: bool = False) -> str | None:
    """
    Return the current Linux PID namespace identifier, or `None` on other platforms or
    when `/proc` belongs to another PID namespace (so its process table cannot be used).
    """
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            if not procfs_known_own and not _procfs_is_own_pidns():
                return None
            return os.readlink("/proc/self/ns/pid") or None
    return None


def _local_timens() -> str | None:
    """
    Return the current Linux time namespace identifier, or `None` on other platforms or
    kernels without time namespaces. `start_ticks` in `/proc/<pid>/stat` is relative to
    the reader's time namespace, so tick counts are comparable only within one.
    """
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            return os.readlink("/proc/self/ns/time") or None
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
    if fields[0] in {"X", "x"}:
        return False, None, None
    if fields[0] == "Z":
        # State `Z` describes the thread-group leader only. A leader that exited while other
        # threads still run (field 20, `num_threads`, above 1) belongs to a live process.
        try:
            if int(fields[17]) <= 1:
                return False, None, None
        except ValueError:
            return None
    try:
        ticks = int(fields[19])
    except ValueError:
        return True, None, None
    ct = (boot_time_s + ticks / clk_tck) if (boot_time_s is not None and clk_tck > 0) else None
    return True, ct, ticks


def _platform_pid_info(
    pid: int, *, procfs_known_own: bool = False
) -> tuple[bool, float | None, int | None] | None:
    """Query platform process state as `(alive, create_time_s, start_ticks)`, or `None`."""
    if sys.platform.startswith("linux"):
        if not procfs_known_own and not _procfs_is_own_pidns():
            # `/proc/<pid>` would describe an unrelated process in another PID namespace.
            return None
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


def _process_identity_times(
    pid: int, *, procfs_known_own: bool = False
) -> tuple[float | None, int | None]:
    """Return `(create_time_s, start_ticks)` for a live local PID, or `(None, None)`."""
    info = _platform_pid_info(pid, procfs_known_own=procfs_known_own)
    return (info[1], info[2]) if (info is not None and info[0]) else (None, None)


def _pid_identity(
    pid: object,
    *,
    expected_create_time: float | None = None,
    expected_start_ticks: int | None = None,
) -> Literal["verified", "unverified", "dead"] | None:
    """
    Classify `pid` against the recorded start (rules 6.3 and 6.4): `"verified"` if it is
    alive and the recorded start matches its start, `"unverified"` if it exists but no
    start could be compared (none recorded, or the process could not be inspected),
    `"dead"` if it is strictly proven dead or reused, and `None` if undetermined.

    A live `pid` proves reuse only when the recorded start is strictly earlier than the
    live process's start. A recorded start later than the live process's start is
    impossible for a real owner (that process has held `pid` since before then), so it
    is treated as unknown rather than as evidence of reuse.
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
                return "dead"
            except PermissionError:
                return "unverified"
            except OSError:
                return None
            return "unverified"
        return None
    alive, actual_ct, actual_ticks = info
    if not alive:
        return "dead"
    if expected_start_ticks is not None and actual_ticks is not None:
        if expected_start_ticks == actual_ticks:
            return "verified"
        return "dead" if expected_start_ticks < actual_ticks else None
    if expected_create_time is not None and actual_ct is not None:
        if expected_create_time < actual_ct - _CREATE_TIME_TOLERANCE_S:
            return "dead"
        if expected_create_time > actual_ct + _CREATE_TIME_TOLERANCE_S:
            return None
        return "verified"
    return "unverified"


def _probe_local_pid(
    pid: object,
    *,
    expected_create_time: float | None = None,
    expected_start_ticks: int | None = None,
) -> bool | None:
    """
    Return `True` if `pid` is alive and not proven reused (`_pid_identity()` verified or
    unverified), `False` if strictly proven dead/recycled, or `None` if undetermined
    (fail closed).
    """
    identity = _pid_identity(
        pid, expected_create_time=expected_create_time, expected_start_ticks=expected_start_ticks
    )
    return None if identity is None else identity != "dead"


def _owner_pid_probe_args(owner: dict[str, object]) -> dict[str, Any]:
    """The `_pid_identity()` / `_probe_local_pid()` arguments for a validated owner."""
    raw_ticks = owner.get("start_ticks")
    raw_ct = owner.get("create_time")
    return {
        "expected_create_time": float(raw_ct) if isinstance(raw_ct, (int, float)) else None,
        "expected_start_ticks": (
            raw_ticks if isinstance(raw_ticks, int) and not isinstance(raw_ticks, bool) else None
        ),
    }


def _build_owner_identity(*, instance_id: str | None) -> dict[str, object]:
    """
    Return the current process's scoped owner-identity sub-object, normalized so that it
    always passes the reader's validation (`_validate_owner`). `instance_id` is the
    caller's resolved instance id (`_resolve_instance_id`), recorded as given.

    A value the reader would reject is recorded as unknown instead: an unusual node name
    becomes `""` (never in local scope) and any other field becomes `null`. The lock then
    works normally and only loses automatic dead-owner recovery, rather than becoming a
    record that its own holder cannot release.
    """
    pid = os.getpid()
    if sys.platform.startswith("linux") and not _procfs_is_own_pidns():
        # `/proc` numbers another PID namespace: record no process identity from it.
        create_time, start_ticks, pidns = None, None, None
    else:
        create_time, start_ticks = _process_identity_times(pid, procfs_known_own=True)
        pidns = _local_pidns(procfs_known_own=True)
    host = platform.node()
    owner: dict[str, object] = {
        "pid": pid,
        "host": host if _is_text_field(host, allow_empty=True) else "",
        "machine_id": _optional_text_or_none(_local_machine_id()),
        "boot_id": _optional_text_or_none(_local_boot_id()),
        "pidns": _optional_text_or_none(pidns),
        "timens": _optional_text_or_none(_local_timens()),
        "instance_id": _optional_text_or_none(instance_id),
        "create_time": create_time if _is_valid_create_time(create_time) else None,
        "start_ticks": start_ticks if start_ticks is not None and start_ticks >= 0 else None,
    }
    return owner


#
# ---- Strict Record Validation (one validator per record type, mirroring the spec) ----


def _is_int(raw: object) -> bool:
    return isinstance(raw, int) and not isinstance(raw, bool)


def _is_text_field(raw: object, *, allow_empty: bool) -> bool:
    """
    Bounded text: at most 255 code points, none of them in `_FORBIDDEN_TEXT_RE` (C0 and
    C1 controls, DEL, surrogates, U+2028, U+2029, and the bidirectional controls).
    """
    return (
        isinstance(raw, str)
        and (allow_empty or bool(raw))
        and len(raw) <= _MAX_TEXT_FIELD_CHARS
        and _FORBIDDEN_TEXT_RE.search(raw) is None
    )


def _is_optional_text_field(raw: object) -> bool:
    return raw is None or _is_text_field(raw, allow_empty=False)


def _optional_text_or_none(raw: str | None) -> str | None:
    return raw if raw is not None and _is_text_field(raw, allow_empty=False) else None


def _is_valid_create_time(raw: object) -> bool:
    """A process start time: a finite number of Unix seconds `> 0` (bools excluded)."""
    if not (_is_int(raw) or isinstance(raw, float)):
        return False
    try:
        value = float(cast(float, raw))
    except OverflowError:
        return False
    return math.isfinite(value) and value > 0


def _is_valid_token(raw: object) -> bool:
    return isinstance(raw, str) and _GENERATED_TOKEN_RE.fullmatch(raw) is not None


def _validate_owner(raw_owner: object) -> dict[str, object] | None:
    """
    Return the `"owner"` identity object if it matches the v1 schema exactly, else `None`.

    Required keys: `pid` (int in `[1, 2**32 - 1]`), `host` (text, may be empty),
    `machine_id`, `boot_id`, `pidns`, `timens`, and `instance_id` (non-empty text or `null`),
    `create_time` (finite number `> 0` or `null`), and `start_ticks` (int `>= 0` or
    `null`). Unknown keys are ignored for `mkdir_lock/v1.x` forward compatibility.
    """
    if not isinstance(raw_owner, dict):
        return None
    owner = {str(k): v for k, v in cast("dict[object, object]", raw_owner).items()}
    if not _OWNER_KEYS <= owner.keys():
        return None
    pid = owner["pid"]
    if not _is_int(pid) or not 1 <= cast(int, pid) <= _MAX_WIN_PID:
        return None
    if not _is_text_field(owner["host"], allow_empty=True):
        return None
    if not all(
        _is_optional_text_field(owner[key])
        for key in ("machine_id", "boot_id", "pidns", "timens", "instance_id")
    ):
        return None
    create_time = owner["create_time"]
    if create_time is not None and not _is_valid_create_time(create_time):
        return None
    start_ticks = owner["start_ticks"]
    if start_ticks is not None and not (_is_int(start_ticks) and cast(int, start_ticks) >= 0):
        return None
    return owner


def _lock_info_schema_error(info: dict[str, object]) -> str:
    """Return `""` if `info` is a valid `lock_info.json` record, else a short reason."""
    if not _is_valid_lock_name(info.get("lock_name")):
        return f"invalid lock_name in {LOCK_INFO_FILE_NAME}"
    if not _is_valid_token(info.get("token")):
        return f"invalid token in {LOCK_INFO_FILE_NAME}"
    if _validate_owner(info.get("owner")) is None:
        return f"invalid owner in {LOCK_INFO_FILE_NAME}"
    return ""


def _is_valid_reclaim_guard(guard: dict[str, object]) -> bool:
    """Return `True` only for a `guard-<id>` record that matches the v1 schema exactly."""
    return (
        _is_compatible_format(guard)
        and guard.get("kind") == "reclaim_guard"
        and _is_valid_lock_name(guard.get("lock_name"))
        and _is_valid_token(guard.get("target_token"))
        and _validate_owner(guard.get("owner")) is not None
    )


def _is_earlier_run_of_this_instance(
    recorded_boot: str | None,
    current_boot: str | None,
    recorded_pidns: str | None,
    current_pidns: str | None,
) -> bool:
    """
    Return `True` if a record that carries this process's own instance id was written in
    another boot or another PID namespace, so its owner cannot still be running.

    The instance-id contract (Instance IDs in the reference) promises that processes
    holding one instance id at the same time share one boot and one PID namespace, so a
    holder outside ours belongs to a run that is over. Host name and machine id are not
    compared: a pod can come back on another node. Boot ids count only in this platform's
    exact kernel form (`_is_exact_boot_id`), and PID namespaces only when both are known.
    """
    if (
        recorded_boot is not None
        and current_boot is not None
        and _is_exact_boot_id(recorded_boot)
        and _is_exact_boot_id(current_boot)
        and recorded_boot != current_boot
    ):
        return True
    return (
        recorded_pidns is not None and current_pidns is not None and recorded_pidns != current_pidns
    )


def _probe_owner_liveness(owner: dict[str, object], *, instance_id: str | None) -> bool | None:
    """
    Check whether a validated `"owner"` identity object belongs to a live local process.

    `instance_id` is the reader's own resolved instance id. Returns `False` only when the
    owner is strictly proven dead (rule 6 of the reference):

    - It carries the reader's instance id and was recorded in another boot or PID
      namespace (`_is_earlier_run_of_this_instance`).
    - It is in scope (the reader's instance id, or this host name and machine id; and this
      PID namespace, boot, and time namespace) and its process has exited or its PID was
      reused. On Windows, which has no exact boot id but records absolute process creation
      times, the instance id or a known machine id scopes `(pid, create_time)` without a
      boot comparison.
    - It names this machine (a known machine id) and PID namespace (on Linux, the initial
      one) in an earlier boot, every process of which has exited.

    Any missing, remote, or mismatched scope fails closed (`None`). Without an instance id
    on both sides, the instance id plays no part.
    """
    same_instance = instance_id is not None and owner.get("instance_id") == instance_id
    host = owner.get("host")
    machine_id = _local_machine_id()
    same_machine = (
        isinstance(host, str)
        and bool(host)
        and host == platform.node()
        and owner.get("machine_id") == machine_id
    )
    if not (same_instance or same_machine):
        return None
    linux = sys.platform.startswith("linux")
    cur_pidns, raw_pidns = _local_pidns(), owner.get("pidns")
    rec_pidns = raw_pidns if isinstance(raw_pidns, str) else None
    cur_boot, raw_boot = _local_boot_id(), owner.get("boot_id")
    rec_boot = raw_boot if isinstance(raw_boot, str) else None
    if same_instance and _is_earlier_run_of_this_instance(rec_boot, cur_boot, rec_pidns, cur_pidns):
        return False
    if linux:
        if rec_pidns is None or cur_pidns is None or rec_pidns != cur_pidns:
            return None
    elif rec_pidns != cur_pidns:
        return None
    if sys.platform == "win32":
        # Creation times are absolute, so a pid reused after a reboot or a clock step shows
        # a later one; the instance id or the machine id (not a boot comparison) keeps the
        # probe on the holder's machine.
        if not same_instance and machine_id is None:
            return None
    else:
        if cur_boot is None or rec_boot is None:
            return None
        if not _boot_ids_match(rec_boot, cur_boot):
            earlier = same_machine and _is_earlier_boot_of_this_machine(
                cast(str, host), machine_id, cur_pidns, rec_boot, cur_boot
            )
            return False if earlier else None
        if linux and owner.get("timens") != _local_timens():
            # `start_ticks` is shown relative to the reader's time namespace.
            return None
    return _probe_local_pid(owner.get("pid"), **_owner_pid_probe_args(owner))


#
# ---- Public Types and Argument Validation ----


_LockHolderState = Literal["running", "contended", "unknown", "dead", "invalid"]


class LockTimeoutError(RuntimeError):
    """
    Raised when a lock cannot be acquired within the requested timeout.

    Inherits from `RuntimeError` rather than `OSError`/`TimeoutError` so
    internal `except OSError:` handlers around filesystem calls never
    accidentally swallow a lock timeout.

    Attributes:
        lock_path: The absolute lock path that could not be acquired.
        holder_token: The token of the valid lock record observed at timeout, or `None`
            if the lock path was absent, unexpected, or not readable. After confirming
            that the holder process is no longer running, an operator can release it
            with `release_mkdir_lock(lock_path, token=holder_token)`.
        holder_state: What this process found at timeout, so code can choose between a
            later retry and an escalation without parsing the message:

            - `"running"`: the holder is running on this machine (a live process has its
              PID and recorded start time), possibly this very process (the lock is not
              reentrant). The lock is busy: retry later.
            - `"contended"`: no lock was held at timeout; it was changing hands. Retry.
            - `"unknown"`: the holder could not be proven dead: it may be running on
              another host or in another container, PID namespace, or boot, or a live
              process has its PID but could not be verified as the holder. Retry within
              the budget for a busy lock, then escalate: a dead holder here stays until
              an operator releases it.
            - `"dead"`: the holder was proven dead but its lock was not reclaimed
              (`reclaim_dead=False`, permission denied, or not before the timeout). A
              retry reclaims it only if this caller already passed `reclaim_dead=True`
              and the timeout came first; otherwise escalate. Never switch
              `reclaim_dead` on to get past it.
            - `"invalid"`: the lock path is not a valid lock. Escalate.
    """

    def __init__(
        self,
        message: str,
        *,
        lock_path: Path,
        holder_token: str | None = None,
        holder_state: _LockHolderState = "unknown",
    ):
        super().__init__(message)
        self.lock_path: Path = lock_path
        self.holder_token: str | None = holder_token
        self.holder_state: _LockHolderState = holder_state

    def __reduce__(self) -> tuple[object, ...]:
        # Keep the keyword-only attributes when the exception crosses a process boundary
        # (multiprocessing and concurrent.futures pickle exceptions raised in workers).
        rebuild = functools.partial(
            type(self),
            lock_path=self.lock_path,
            holder_token=self.holder_token,
            holder_state=self.holder_state,
        )
        return rebuild, self.args, self.__dict__


class LockLostError(RuntimeError):
    """
    Raised by `mkdir_lock()` on a normal exit from its `with` block when the lock was
    no longer held by this acquisition at release time (an operator released it, a
    reclaimer judged the holder dead, or the directory was removed by hand).

    The critical section may not have been exclusive. When the block itself raised,
    the loss is logged as a warning instead, so the original exception propagates.

    Attributes:
        lock_path: The absolute lock path.
        token: The token of the acquisition that was lost.
    """

    def __init__(self, message: str, *, lock_path: Path, token: str):
        super().__init__(message)
        self.lock_path: Path = lock_path
        self.token: str = token

    def __reduce__(self) -> tuple[object, ...]:
        rebuild = functools.partial(type(self), lock_path=self.lock_path, token=self.token)
        return rebuild, self.args, self.__dict__


@dataclass(frozen=True)
class MkdirLock:
    """
    Handle returned by `acquire_mkdir_lock()` for split acquire/release lock flows,
    bound to the acquisition's `token`, the lock directory's `(dev, ino)`, and the
    acquiring process's `pid`. `instance_id` is the instance id the acquisition recorded
    (`None` if none), which `release()` records too.

    The lock belongs to the acquiring process: its owner record names that `pid`, and
    other processes may reclaim the lock once that process exits. A forked child neither
    holds nor releases its parent's lock, so `release()` refuses to run in any other
    process. To release a lock from another process deliberately (operator recovery),
    call `release_mkdir_lock(lock_path, token=...)`.

    See https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
    for design rationale and the `mkdir_lock/v1.0` format and protocol specification.
    """

    lock_path: Path
    token: str
    dev: int
    ino: int
    pid: int
    instance_id: str | None = None
    _released: bool = field(default=False, init=False, repr=False, compare=False)

    @property
    def released(self) -> bool:
        """`True` once `release()` has released this acquisition."""
        return self._released

    def release(self) -> bool:
        """
        Release this acquisition if `lock_path` still holds it.

        Inside `with mkdir_lock(...)`, an early `release()` ends the critical section
        there, and the `with` block then skips its own release.

        Returns:
            `True` if this call released the lock; `False` if the lock was no longer
            held by this acquisition (already released by this handle, or released or
            reclaimed by someone else).

        Raises:
            RuntimeError: If called from a process other than the one that acquired
                the lock (for example, a forked child).
            OSError: On filesystem errors; the lock may still be held, and calling
                `release()` again is safe.
        """
        if os.getpid() != self.pid:
            raise RuntimeError(
                f"refusing to release lock {self.lock_path} from pid {os.getpid()}: it was "
                f"acquired by pid {self.pid}, and a forked child never owns its parent's "
                f"lock (use release_mkdir_lock(lock_path, token=...) for a deliberate "
                f"cross-process release)"
            )
        if self._released:
            return False
        released = _release_checked(
            self.lock_path,
            token=self.token,
            expected_dev=self.dev,
            expected_ino=self.ino,
            instance_id=self.instance_id,
        )
        if released:
            object.__setattr__(self, "_released", True)
        return released


@dataclass(frozen=True)
class _LockInspection:
    kind: Literal["absent", "valid", "not_a_dir", "unexpected"]
    dev: int = 0
    ino: int = 0
    mtime: float = 0.0
    info: dict[str, object] | None = None
    detail: str = ""
    uid: int = -1
    """The lock directory's owning user id as this mount reports it (`-1` if unknown)."""
    gid: int = -1
    """The lock directory's group id as this mount reports it (`-1` if unknown)."""

    @property
    def token(self) -> str | None:
        """The validated token of a `valid` inspection (validated at parse time)."""
        raw = self.info.get("token") if self.info is not None else None
        return raw if isinstance(raw, str) else None

    @property
    def owner(self) -> dict[str, object] | None:
        return _validate_owner(self.info.get("owner")) if self.info is not None else None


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
    if not _is_valid_lock_name(path.name):
        raise ValueError(
            f"invalid lock path name: {raw!r} (the final component must be at most "
            f"{_MAX_TEXT_FIELD_CHARS} characters with no control, line or paragraph "
            f"separator, bidirectional formatting, '/', or '\\' characters, and must not "
            f"match the reserved '.<name>{_LOCKTMP_SUFFIX}' administration-directory pattern "
            f"in any letter case)"
        )
    if not path.is_absolute():
        anchored = Path(os.getcwd()) / path
        path = anchored if anchored.is_absolute() else Path(os.path.abspath(raw))
    return path


_UNEXPANDED_REFERENCE_RE = re.compile(r"\$\([A-Za-z_][A-Za-z0-9_]*\)|\$\{[A-Za-z_][A-Za-z0-9_]*\}")
"""A Kubernetes `$(NAME)` or shell `${NAME}` reference left unexpanded in an instance id."""


def _resolve_instance_id(instance_id: object) -> str | None:
    """
    Return the instance id a lock call records and judges owners by: `instance_id` if
    given, else `$STRIF_LOCK_INSTANCE_ID` (unset or empty: `None`). Raise `ValueError`
    for a value that fails the text rule (empty, over 255 characters, or containing a
    control, line or paragraph separator, or bidirectional formatting character), is
    blank (empty after `str.strip()`), or contains an unexpanded `$(NAME)` or `${NAME}`
    reference, so an invalid id is never silently recorded as none, and a template that
    rendered blank or unexpanded never becomes an id that every replica shares.
    """
    source = "instance_id"
    if instance_id is None:
        instance_id = os.environ.get(LOCK_INSTANCE_ID_ENV) or None
        if instance_id is None:
            return None
        source = f"${LOCK_INSTANCE_ID_ENV}"
    if not isinstance(instance_id, str):
        raise ValueError(
            f"invalid {source}: a {type(instance_id).__name__} (an instance id is a string)"
        )
    shown = repr(instance_id[:64]) + ("..." if len(instance_id) > 64 else "")
    if not _is_text_field(instance_id, allow_empty=False):
        why = (
            f"an instance id is a string of 1 to {_MAX_TEXT_FIELD_CHARS} characters with no "
            f"control, line or paragraph separator, or bidirectional formatting characters"
        )
    elif not instance_id.strip():
        why = "an instance id must not be blank"
    elif ref := _UNEXPANDED_REFERENCE_RE.search(instance_id):
        why = (
            f"it contains the unexpanded reference {ref.group()}, which every replica would "
            f"share: define that variable first, or set the id another way"
        )
    else:
        return instance_id
    raise ValueError(f"invalid {source}: {shown} ({why})")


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
    with _release_locks_guard:
        entry = _RELEASE_LOCKS.get(key)
        if entry is None:
            guard = threading.RLock()
            _RELEASE_LOCKS[key] = (guard, 1)
        else:
            guard, count = entry
            _RELEASE_LOCKS[key] = (guard, count + 1)
    try:
        with guard:
            yield
    finally:
        with _release_locks_guard:
            # After a fork in the middle of a release, the child's table was reset.
            entry = _RELEASE_LOCKS.get(key)
            if entry is not None and entry[0] is guard:
                if entry[1] <= 1:
                    del _RELEASE_LOCKS[key]
                else:
                    _RELEASE_LOCKS[key] = (guard, entry[1] - 1)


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
    else:  # Windows fallback (no pinned directory handles)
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
    """
    Lock basename grammar shared by writers and readers: a non-empty text field (see
    `_is_text_field`), not `.` or `..`, with no `/` or `\\`, and not shaped like an
    administration directory (`.<name>.locktmp`, in any letter case), which would alias
    another lock's one on a case-insensitive volume.
    """
    if not _is_text_field(raw, allow_empty=False):
        return False
    assert isinstance(raw, str)
    if raw in {".", ".."} or "/" in raw or "\\" in raw:
        return False
    return not (raw.startswith(".") and raw.translate(_LOCKTMP_CASE_FOLD).endswith(_LOCKTMP_SUFFIX))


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
    """`info` must already be a validated `lock_info.json` record (see `_parse_lock_info`)."""
    tok = info.get("token")
    if not _owner_lock_name_matches(lock_path, locktmp, info.get("lock_name")):
        return False
    if kind in {"stage", "stale"}:
        return suffix_token is not None and tok == suffix_token
    # kind == "clean"
    return suffix_token is None or tok == suffix_token


_SidecarVerdict = Literal["empty", "abandoned", "valid", "skip"]
"""
How a sidecar directory may be pruned: `"empty"` (no entries), `"abandoned"` (a
directory whose only entry is a zero-length regular `lock_info.json`: a stage whose
writer died between creating and writing it, or a record whose data an unclean shutdown
lost), `"valid"` (a matching record), or `"skip"` (anything else is left alone).
"""


def _verify_sidecar_dir_fd(
    dir_fd: int,
    lock_path: Path,
    locktmp: Path,
    *,
    kind: Literal["stage", "stale", "clean"],
    suffix_token: str | None,
) -> _SidecarVerdict:
    entries = os.listdir(dir_fd)
    if not entries:
        return "empty" if kind in {"stage", "clean"} else "skip"
    if entries != [LOCK_INFO_FILE_NAME]:
        return "skip"
    rst = os.stat(LOCK_INFO_FILE_NAME, dir_fd=dir_fd, follow_symlinks=False)
    if stat.S_ISREG(rst.st_mode) and rst.st_size == 0:
        return "abandoned"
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
) -> _SidecarVerdict:  # Windows fallback (no pinned directory handles)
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
        if rst.st_size == 0:
            return "abandoned"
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
            if verdict in {"valid", "abandoned"}:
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
    else:  # Windows fallback (no pinned directory handles)
        verdict = _verify_sidecar_dir_win(
            cleanup_path, lock_path, locktmp, kind="clean", suffix_token=suffix_token
        )
        if verdict == "skip":
            return False
        if verdict in {"valid", "abandoned"}:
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
    else:  # Windows fallback (no pinned directory handles)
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
    lock_path: Path, target_token: str, *, instance_id: str | None, raise_on_error: bool = False
) -> Path | None:
    """Atomically publish a regular-file hazard pointer inside `.<name>.locktmp/`."""
    encoded = json.dumps(
        {
            "format": LOCK_FORMAT_VERSION,
            "kind": "reclaim_guard",
            "lock_name": lock_path.name,
            "target_token": target_token,
            "owner": _build_owner_identity(instance_id=instance_id),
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
) -> tuple[Literal["ok", "absent", "unreadable", "invalid"], dict[str, object] | None]:
    """
    Read a `guard-<id>` (or temporary `clean-<id>`) file without following symlinks.

    Returns `"ok"` with a schema-valid guard record, `"absent"` on `ENOENT`,
    `"unreadable"` on any other I/O error (including `ESTALE`), or `"invalid"` when the
    entry exists but is not a regular file holding a schema-valid guard record.
    """
    raw_bytes: bytes
    if _PINNED_DIR_HANDLES:
        try:
            fd = os.open(guard_path, os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK)
        except FileNotFoundError:
            return "absent", None
        except OSError as exc:
            return ("invalid" if exc.errno in {errno.ELOOP, errno.EISDIR} else "unreadable"), None
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size > _MAX_OWNER_BYTES:
                return "invalid", None
            buf = bytearray()
            while len(buf) <= _MAX_OWNER_BYTES and (chunk := os.read(fd, 65_536)):
                buf.extend(chunk)
            if len(buf) > _MAX_OWNER_BYTES:
                return "invalid", None
            raw_bytes = bytes(buf)
        except OSError:
            return "unreadable", None
        finally:
            os.close(fd)
    else:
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
            return "invalid", None
        try:
            with guard_path.open("rb") as fh:
                raw_bytes = fh.read(_MAX_OWNER_BYTES + 1)
        except FileNotFoundError:
            return "absent", None
        except OSError:
            return "unreadable", None
        if len(raw_bytes) > _MAX_OWNER_BYTES:
            return "invalid", None

    try:
        decoded = cast(object, json.loads(raw_bytes.decode("utf-8")))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return "invalid", None
    if not isinstance(decoded, dict):
        return "invalid", None
    guard = {str(k): v for k, v in cast("dict[object, object]", decoded).items()}
    return ("ok", guard) if _is_valid_reclaim_guard(guard) else ("invalid", None)


def _mtime_before(path: Path, cutoff_s: float) -> bool:
    try:
        return os.lstat(path).st_mtime < cutoff_s
    except OSError:
        return False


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
    try:  # Windows fallback (no pinned directory handles)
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
    trust_dead: bool,
    instance_id: str | None,
    invalid_cutoff_s: float | None = None,
) -> tuple[bool, set[str]]:
    """
    Scan `.<name>.locktmp/` for active `guard-*` hazard pointers.

    Returns `(block_all_stale, blocked_stale_tokens)`. Because all spellings of
    the same lock on case-insensitive volumes map to the same `.<name>.locktmp/`
    directory and guard entries carry no lock-name prefix, guards are matched by
    `target_token` regardless of path casing. Any unreadable (including `ESTALE`)
    guard, or an unreadable/symlinked `locktmp`, fails closed (`block_all_stale =
    True`) and is left intact. An invalid guard (not a regular file holding a
    schema-valid record) also fails closed, unless `invalid_cutoff_s` is given and its
    mtime is older than that cutoff: no `strif` writer ever publishes an invalid
    guard, so one that outlives the retention period cannot protect a live operation
    and must not wedge tombstone pruning forever. Invalid guards are never deleted here.

    With `trust_dead=True`, a verified guard whose owning process is strictly proven dead
    (`False`, judged with the caller's `instance_id`) is unlinked and blocks nothing. With
    `trust_dead=False` (a caller that passed `reclaim_dead=False`, and every release), no
    liveness inference is acted on: every verified guard blocks its token and none is
    deleted.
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
        if status == "invalid" and (
            invalid_cutoff_s is not None and _mtime_before(guard_path, invalid_cutoff_s)
        ):
            continue
        guard_owner = _validate_owner(guard.get("owner")) if guard is not None else None
        if status != "ok" or guard is None or guard_owner is None:
            block_all_stale = True
            continue
        if trust_dead and _probe_owner_liveness(guard_owner, instance_id=instance_id) is False:
            if _GUARD_ENTRY_RE.fullmatch(name) is not None and _owner_lock_name_matches(
                lock_path, locktmp, guard.get("lock_name")
            ):
                _unlink_reclaim_guard(guard_path)
            continue
        blocked_tokens.add(cast(str, guard["target_token"]))
    return block_all_stale, blocked_tokens


def _prune_expired_sidecars(
    lock_path: Path,
    retention_s: float,
    *,
    now_s: float | None = None,
    exclude_names: frozenset[str] = _EMPTY_NAMES,
    trust_dead: bool,
    instance_id: str | None,
) -> bool:
    """
    Prune `.<name>.locktmp/` entries older than `retention_s`: verified stage, clean, and
    tombstone directories, abandoned (zero-length) crash leftovers, and, with
    `trust_dead=True`, guards whose owners are strictly proven dead (judged with the
    caller's `instance_id`, which the pruner's own guards also record). Returns `True` if
    anything was pruned.
    """
    locktmp = _locktmp_dir(lock_path)
    list_status, names = _list_locktmp_entries(locktmp)
    if list_status == "absent":
        return False
    if list_status != "ok":
        log.debug("Could not scan %s for expired lock sidecars", locktmp)
        return False

    stage_or_clean: list[tuple[Path, Literal["stage", "clean"], str | None, float]] = []
    stale_candidates: list[tuple[Path, str, float]] = []
    clean_files: list[tuple[Path, os.stat_result]] = []
    saw_guard = False
    pruned_any = False

    for name in names:
        if name in exclude_names:
            continue
        if name.startswith("guard-"):
            saw_guard = True
            if _GUARD_ENTRY_RE.fullmatch(name) is not None:
                # A zero-length guard is an unclean shutdown's leftover (no writer publishes
                # one): prune it after the retention period like other abandoned entries.
                with contextlib.suppress(OSError):
                    gst = os.lstat(locktmp / name)
                    if stat.S_ISREG(gst.st_mode) and gst.st_size == 0:
                        clean_files.append((locktmp / name, gst))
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
                clean_files.append((entry_path, est))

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

    for file_path, est in clean_files:
        assert resolved_now is not None
        if (resolved_now - est.st_mtime) > retention_s:
            with contextlib.suppress(OSError):
                if est.st_size == 0:
                    # An abandoned write (a guard being staged, or a clock probe) whose
                    # writer died between creating and writing it, or a guard whose data an
                    # unclean shutdown lost. The age rule protects a writer that is still
                    # between the two calls.
                    cur = os.lstat(file_path)
                    if (
                        stat.S_ISREG(cur.st_mode)
                        and cur.st_size == 0
                        and (cur.st_dev, cur.st_ino) == (est.st_dev, est.st_ino)
                        and (resolved_now - cur.st_mtime) > retention_s
                    ):
                        _retry_win_permission(functools.partial(os.unlink, file_path))
                        pruned_any = True
                    continue
                if not file_path.name.startswith("clean-"):
                    continue
                status, guard = _read_reclaim_guard_file(file_path)
                guard_owner = _validate_owner(guard.get("owner")) if guard is not None else None
                if (
                    trust_dead
                    and status == "ok"
                    and guard is not None
                    and guard_owner is not None
                    and _owner_lock_name_matches(lock_path, locktmp, guard.get("lock_name"))
                    and _probe_owner_liveness(guard_owner, instance_id=instance_id) is False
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
        invalid_cutoff_s = resolved_now - retention_s if resolved_now is not None else None
        block_all, blocked_tokens = _scan_reclaim_guards(
            lock_path,
            trust_dead=trust_dead,
            instance_id=instance_id,
            invalid_cutoff_s=invalid_cutoff_s,
        )
        for stale_path, tok in expired_stale:
            if block_all or tok in blocked_tokens:
                continue
            # Serialize stale-<tok> pruning with a hazard guard so a paused concurrent pruner
            # can never detach a freshly recreated stale-<tok> while a reclaimer holds a guard.
            guard_path = _publish_reclaim_guard(lock_path, tok, instance_id=instance_id)
            if guard_path is None:
                continue
            try:
                g_block_all, g_blocked = _scan_reclaim_guards(
                    lock_path,
                    exclude_names=frozenset({guard_path.name}),
                    trust_dead=trust_dead,
                    instance_id=instance_id,
                    invalid_cutoff_s=invalid_cutoff_s,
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


_FSYNC_UNSUPPORTED_ERRNOS = frozenset(
    {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, getattr(errno, "ENOSYS", errno.EINVAL)}
)
# The Win32 errors with which `FlushFileBuffers` reports a volume or redirector that does
# not implement flushing.
_WIN_FLUSH_UNSUPPORTED_ERRORS = frozenset({_WIN_ERROR_INVALID_FUNCTION, _WIN_ERROR_NOT_SUPPORTED})


def _win_flush_file_buffers(fd: int) -> bool:
    """
    Flush `fd` with `FlushFileBuffers`, as `os.fsync()` does on Windows, but keep the Win32
    error: `os.fsync()` there is the C runtime's `_commit()`, which reports every failure
    as `EBADF`. Return `False` if `ctypes` or `msvcrt` is unavailable, and `True` once the
    flush succeeds or the volume reports that it does not implement flushing. Raise
    `OSError` carrying the Win32 error for any other failure.
    """
    ct = _import_ctypes()
    k32 = _win_kernel32()
    set_last_error = getattr(ct, "set_last_error", None) if ct is not None else None
    get_last_error = getattr(ct, "get_last_error", None) if ct is not None else None
    if k32 is None or set_last_error is None or get_last_error is None:
        return False
    try:
        import msvcrt
    except ImportError:
        return False
    set_last_error(0)
    if not k32.FlushFileBuffers(msvcrt.get_osfhandle(fd)):
        err = int(get_last_error())
        if err not in _WIN_FLUSH_UNSUPPORTED_ERRORS:
            raise OSError(None, "FlushFileBuffers failed", None, err)
    return True


def _fsync_if_supported(fd: int) -> None:
    """Flush a descriptor to storage, ignoring only filesystems that do not support it."""
    if sys.platform == "win32" and _win_flush_file_buffers(fd):
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in _FSYNC_UNSUPPORTED_ERRNOS:
            raise


def _fsync_dir_if_supported(path: Path) -> None:
    """Make a directory's entries durable where the platform supports it (not Windows)."""
    if not _O_DIRECTORY:
        return
    try:
        dir_fd = os.open(path, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)
    except OSError:
        return
    try:
        _fsync_if_supported(dir_fd)
    finally:
        os.close(dir_fd)


class _StageVanishedError(Exception):
    """
    Raised by `_prepare_stage_dir()` when a step that can see a vanished stage did:
    creating the stage directory (`ENOENT`, or `EEXIST` from a retransmitted `MKDIR`),
    creating its record (`ENOENT` or `EEXIST`), or the final `lstat` (`ENOENT`). `error`
    is that step's error. A flush or `close()` failure is never one of these, whatever its
    class: it fails the acquisition.
    """

    def __init__(self, error: OSError) -> None:
        super().__init__(str(error))
        self.error: OSError = error


def _prepare_stage_dir(
    lock_path: Path, token: str, *, instance_id: str | None
) -> tuple[Path, os.stat_result]:
    encoded = json.dumps(
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": lock_path.name,
            "token": token,
            "owner": _build_owner_identity(instance_id=instance_id),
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
            except FileExistsError as exc:
                # Only this call could have created a name with a fresh 96-bit token, so this
                # is a retransmitted MKDIR whose first reply was lost: remove the empty
                # directory and let the caller stage again under a fresh token.
                with contextlib.suppress(OSError):
                    os.rmdir(candidate)
                raise _StageVanishedError(exc) from exc
            except OSError as exc:
                if (
                    _is_locktmp_race_error(exc)
                    and attempt + 1 < _LOCKTMP_RACE_RETRIES
                    and lock_path.parent.is_dir()
                ):
                    _locktmp_retry_backoff(attempt)
                    continue
                if isinstance(exc, FileNotFoundError):
                    raise _StageVanishedError(exc) from exc
                raise
        assert stage_dir is not None
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC
        try:
            fd = os.open(stage_dir / LOCK_INFO_FILE_NAME, flags, 0o644)
        except (FileNotFoundError, FileExistsError) as exc:
            # The stage was pruned during a pause, or a retransmitted exclusive create.
            raise _StageVanishedError(exc) from exc
        written = 0
        while written < len(encoded):
            n = os.write(fd, encoded[written:])
            if n <= 0:
                raise OSError("short write while staging lock owner record")
            written += n
        # Make the record durable before the commit rename can be: otherwise an unclean
        # shutdown can keep the rename and lose the data, leaving an empty record at
        # lock_path that no rule may reclaim. This holds only where the flush reaches
        # stable storage: macOS fsync() leaves the drive's cache unflushed, so a power
        # loss there can still leave an empty record (see Durability in the reference).
        # A flush error, including one reported by close(), propagates as it is: on Windows
        # CPython can build FileNotFoundError or FileExistsError from a Win32 code, which
        # must not read as a vanished stage.
        _fsync_if_supported(fd)
        # Detach fd before closing so an NFS flush error on close() never triggers a
        # second os.close() (which would mask the original error with EBADF or close a reused fd).
        fd_to_close = fd
        fd = -1
        os.close(fd_to_close)
        _fsync_dir_if_supported(stage_dir)
        try:
            return stage_dir, os.lstat(stage_dir)
        except FileNotFoundError as exc:
            raise _StageVanishedError(exc) from exc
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
    if schema_error := _lock_info_schema_error(info):
        return None, schema_error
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
                    "unexpected",
                    fst.st_dev,
                    fst.st_ino,
                    fst.st_mtime,
                    detail=detail,
                    uid=fst.st_uid,
                    gid=fst.st_gid,
                )
            return _LockInspection(
                "valid",
                fst.st_dev,
                fst.st_ino,
                fst.st_mtime,
                info=info,
                uid=fst.st_uid,
                gid=fst.st_gid,
            )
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

    try:  # Windows fallback (no pinned directory handles)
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
        "unexpected", st.st_dev, st.st_ino, st.st_mtime, detail=m, uid=st.st_uid, gid=st.st_gid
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
        _LockInspection(
            "valid", st.st_dev, st.st_ino, st.st_mtime, info=info, uid=st.st_uid, gid=st.st_gid
        )
        if info
        else bad(parse_detail)
    )


def _quarantine_dead_lock(
    lock_path: Path,
    inspection: _LockInspection,
    *,
    instance_id: str | None,
    deadline: float | None = None,
    own_uid: int | None = None,
) -> Literal["quarantined", "failed", "denied"]:
    """
    Move a verified dead owner's lock to `stale-<token>`.

    Returns `"denied"` when a POSIX permission error blocked the move of a lock that
    belongs to another user than `own_uid`, so the caller can report the ownership
    mismatch once. Any other permission or busy error is treated as transient and
    returns `"failed"`, so the caller retries on its next poll.
    """
    if (token := inspection.token) is None:
        return "failed"

    def _denied_or_failed() -> Literal["failed", "denied"]:
        if sys.platform != "win32" and _is_other_users_lock(inspection, own_uid):
            return "denied"
        return "failed"

    try:
        guard_path = _publish_reclaim_guard(
            lock_path, token, instance_id=instance_id, raise_on_error=True
        )
    except OSError as exc:
        log.debug("Could not publish reclaim guard for %s: %s", lock_path, exc)
        return _denied_or_failed() if _is_transient_denial(exc) else "failed"
    assert guard_path is not None
    tombstone = _locktmp_dir(lock_path) / f"stale-{token}"
    effective_deadline = time.monotonic() + _WIN_RETRY_S if deadline is None else deadline
    try:
        while True:
            try:
                cur_insp = _inspect_lock_path(lock_path, raise_on_error=True)
                if cur_insp.kind == "absent":
                    return "quarantined"
                if cur_insp.kind != "valid" or cur_insp.token != token:
                    return "failed"
                if inspection.ino != 0 and (cur_insp.dev, cur_insp.ino) != (
                    inspection.dev,
                    inspection.ino,
                ):
                    return "failed"
                # Refresh mtime BEFORE renaming so stale-<token> is never visible with an
                # expired mtime (which a concurrent acquirer's sidecar pruner could delete).
                refresh = _refresh_verified_dead_dir_mtime(lock_path, cur_insp, raise_on_error=True)
                if refresh == "absent":
                    return "quarantined"
                if refresh != "ok":
                    return "failed"
                os.rename(lock_path, tombstone)
            except FileNotFoundError:
                return "quarantined"
            except PermissionError as exc:
                if sys.platform != "win32":
                    log.debug(
                        "Could not quarantine dead lock %s -> %s: %s", lock_path, tombstone, exc
                    )
                    return _denied_or_failed()
                if (remaining := effective_deadline - time.monotonic()) <= 0:
                    log.debug(
                        "Could not quarantine dead lock %s -> %s: %s", lock_path, tombstone, exc
                    )
                    return "failed"
                time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                continue
            except FileExistsError:
                return "failed"
            except OSError as exc:
                log.debug("Could not quarantine dead lock %s -> %s: %s", lock_path, tombstone, exc)
                return "failed"
            _touch_dir_nofollow(tombstone)
            return "quarantined"
    finally:
        _unlink_reclaim_guard(guard_path)
        _try_remove_empty_locktmp(lock_path)


def _with_cross_user_hint(exc: OSError, action: str) -> PermissionError:
    """Re-describe a POSIX `EACCES`/`EPERM` so it names the likely ownership mismatch."""
    return PermissionError(
        exc.errno, f"{exc.strerror or exc} ({action}; {_CROSS_USER_HINT})", exc.filename
    )


def _is_transient_denial(exc: OSError) -> bool:
    """
    Return `True` for errors that a rename or create may report only for a moment:
    `EACCES`/`EPERM` (an SMB server refusing to rename a directory with open files
    below it, or another user's short-lived `.<name>.locktmp/`) and `EBUSY` (an SMB
    sharing violation). Callers re-inspect and retry for a bounded time before failing.
    """
    return isinstance(exc, PermissionError) or exc.errno == errno.EBUSY


def _is_other_users_lock(insp: _LockInspection, own_uid: int | None) -> bool:
    """
    Return `True` if the inspected lock directory belongs to a different user than
    `own_uid` (the owner of a directory this caller just created on the same mount).

    Comparing with a directory created on the same mount, rather than with
    `os.geteuid()`, keeps mounts that report one fixed owner for every file (such as
    SMB mounted with `uid=`) on the same-user path.
    """
    return own_uid is not None and insp.uid >= 0 and insp.uid != own_uid


def _locktmp_shuts_out_holder(lock_path: Path, insp: _LockInspection) -> bool:
    """
    Return `True` if the owner of another user's lock could not write into the current
    `.<name>.locktmp/`, so that a waiter keeping its stage there would block the holder's
    release (which publishes a guard and its tombstone inside `.<name>.locktmp/`).

    The holder can write when it is root (uid 0 on disk, so not squashed), when it owns
    `.<name>.locktmp/`, when the directory is group-writable with the lock's group (the
    documented shared-group setup: umask `002` on a setgid parent), or when it is
    writable by everyone.
    """
    if insp.uid == 0:
        return False
    try:
        st = os.lstat(_locktmp_dir(lock_path))
    except OSError:
        return False
    if st.st_uid == insp.uid:
        return False
    group_wx = stat.S_IWGRP | stat.S_IXGRP
    if st.st_mode & group_wx == group_wx and insp.gid >= 0 and st.st_gid == insp.gid:
        return False
    other_wx = stat.S_IWOTH | stat.S_IXOTH
    return st.st_mode & other_wx != other_wx


_TimeoutVerdict = Literal[
    "self", "running", "unverified", "unknown", "dead", "contended", "invalid"
]
_HOLDER_STATES: dict[_TimeoutVerdict, _LockHolderState] = {
    "self": "running",
    "running": "running",
    "unverified": "unknown",
    "unknown": "unknown",
    "dead": "dead",
    "contended": "contended",
    "invalid": "invalid",
}


def _judge_holder_at_timeout(insp: _LockInspection, *, instance_id: str | None) -> _TimeoutVerdict:
    """
    Diagnose the lock path at timeout for the message and `LockTimeoutError.holder_state`.
    Rule 6's alive only means that a process with the holder's PID exists and could not be
    told apart from it; a running verdict here also needs the recorded start to match
    (`"self"` when that process is this one), and is otherwise `"unverified"`.
    """
    if insp.kind in {"unexpected", "not_a_dir"}:
        return "invalid"
    if insp.kind != "valid" or insp.token is None:
        return "contended"
    owner = insp.owner
    if owner is None:
        return "unknown"
    liveness = _probe_owner_liveness(owner, instance_id=instance_id)
    if liveness is None:
        return "unknown"
    if liveness is False:
        return "dead"
    pid = owner.get("pid")
    identity = _pid_identity(pid, **_owner_pid_probe_args(owner))
    if identity == "verified":
        return "self" if pid == os.getpid() else "running"
    if identity == "dead":  # It exited since the verdict above.
        return "dead"
    return "unverified" if identity == "unverified" else "unknown"


def _format_timeout_message(
    lock_path: Path,
    timeout: float,
    insp: _LockInspection,
    now_s: float,
    *,
    verdict: _TimeoutVerdict,
    reclaim_dead: bool = True,
    reclaim_denied: bool = False,
    last_denied: OSError | None = None,
) -> str:
    """
    Describe a timeout for the operator. For a valid holder, `verdict` is this process's
    diagnosis (`_judge_holder_at_timeout`): every case except a verified running holder
    names the token-bound release call.
    """
    if verdict == "invalid":
        detail = insp.detail or "unexpected lock path state"
        action = (
            f"this is not a valid {LOCK_FORMAT_VERSION} lock: stop every process that uses "
            f"it, then remove {lock_path} and {_locktmp_dir(lock_path)} "
            f"(see Operator Recovery in {_REFERENCE_URL})"
        )
    elif verdict != "contended" and insp.token is not None:
        owner = insp.owner or {}
        host = owner.get("host")
        # Validated owner text passes the text rule (at most 255 characters, no controls,
        # separators, or bidirectional formatting characters), so it is shown whole.
        shown_host = host if isinstance(host, str) else "?"
        detail = (
            f"held by pid={owner.get('pid', '?')} host={shown_host!r} token={insp.token} "
            f"age={max(0.0, now_s - insp.mtime):.1f}s"
        )
        release = f"release_mkdir_lock({str(lock_path)!r}, token={insp.token!r})"
        if verdict == "self":
            action = (
                "this process holds the lock, and the lock is not reentrant: acquiring it "
                "again cannot succeed until this process releases it"
            )
        elif verdict == "running":
            action = (
                "the holder is running on this machine (a live process has its PID and start "
                "time), so the lock is in use: wait for it, or pass a longer timeout"
            )
        elif verdict == "dead" and not reclaim_dead:
            action = (
                f"the holder is not running, but its lock was not reclaimed (reclaim_dead=False): "
                f"once you have confirmed that, release the lock with {release}"
            )
        elif verdict == "dead" and reclaim_denied:
            action = (
                f"the holder is not running, but this process may not reclaim its lock "
                f"(permission denied; {_CROSS_USER_HINT}): once you have confirmed that, "
                f"release the lock as a user who may replace it, with {release}"
            )
        elif verdict == "dead":
            action = (
                f"the holder is not running, but its lock was not reclaimed before the timeout: "
                f"retry, or once you have confirmed that, release the lock with {release}"
            )
        elif verdict == "unverified":
            whose = " (this process)" if owner.get("pid") == os.getpid() else ""
            action = (
                f"a process with the holder's PID{whose} exists on this machine, but its start "
                f"time could not be checked against the record, so this process cannot prove "
                f"that the holder has exited: if the holder is no longer running, "
                f"release the lock with {release}"
            )
        else:
            action = (
                f"this process cannot prove that the holder has exited (it may run on "
                f"another host, in another container or PID namespace, or in an earlier "
                f"boot): if that process is no longer running, release the lock with {release}"
            )
    else:
        detail = "contended by another process"
        action = "retry, or pass a longer timeout"
    message = f"could not acquire lock {lock_path} within {timeout:g}s ({detail}); {action}"
    if last_denied is not None:
        message += (
            f"; the last attempt to publish the lock was refused with {last_denied}, which was "
            f"treated as contention because the lock belongs to this user"
        )
    return message


_RECONCILE_ATTEMPTS = 3
_RECONCILE_POLL_S = 0.01


def _reconcile_lost_rename(
    path: Path, token: str, stage_stat: os.stat_result
) -> _LockInspection | None:
    """
    Decide whether a commit rename that reported `ENOENT` (for a stage directory that no
    longer exists) actually published our stage, as after a lost NFSv3 `RENAME` reply.

    The staged inode is the deciding fact. Returns the inspection of our committed lock,
    or `None` if `lock_path` is absent or holds a different lock. When `lock_path` holds
    our staged inode but its record is inconclusive (for example a transient `ENOENT`
    on `lock_info.json`), it re-inspects a bounded number of times. If the record is still
    inconclusive, it raises `OSError` so the caller's cleanup reconciles against the exact
    `(token, dev, ino)` instead of discarding the staged identity. Strict inspection
    errors (`EIO`, `ESTALE`) propagate for the same reason.
    """
    insp = _LockInspection(kind="absent")
    for attempt in range(_RECONCILE_ATTEMPTS):
        insp = _inspect_lock_path(path, raise_on_error=True)
        same_inode = (
            stage_stat.st_ino != 0
            and insp.ino != 0
            and (insp.dev, insp.ino) == (stage_stat.st_dev, stage_stat.st_ino)
        )
        if insp.kind == "valid":
            if insp.token == token and (stage_stat.st_ino == 0 or same_inode):
                return insp
            return None
        if insp.kind != "unexpected" or not same_inode:
            return None
        if attempt + 1 < _RECONCILE_ATTEMPTS:
            time.sleep(_RECONCILE_POLL_S)
    raise OSError(
        f"could not confirm whether lock {path} was acquired: the lock path holds the staged "
        f"directory, but {insp.detail or 'its record is unreadable'}"
    )


def acquire_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_S,
    poll_interval: float = DEFAULT_LOCK_POLL_INTERVAL_S,
    reclaim_dead: bool = True,
    make_parents: bool = False,
    instance_id: str | None = None,
) -> MkdirLock:
    """
    Acquire an exclusive directory lock at `lock_path` and return a bound `MkdirLock`.

    Stages `.<name>.locktmp/stage-<id>/lock_info.json`, makes it durable, publishes it
    to `lock_path` in one atomic `os.rename()` syscall, refreshes `lock_path`'s mtime on
    commit (best effort; that mtime shows the acquisition time until a release or reclaim
    attempt refreshes it again), and removes `.<name>.locktmp/` when empty. The lock is
    not reentrant: a second acquire of the same path, even from the same thread, waits
    like any other contender.

    Example:

    ```python
    lock = acquire_mkdir_lock("/shared/data/index.lock", timeout=15.0)
    try:
        rebuild_index()
    finally:
        lock.release()
    ```

    Args:
        lock_path: Target directory path representing the mutex. Its final component
            must be at most 255 characters with no control, line or paragraph
            separator, or bidirectional formatting characters and no `/` or `\\`, must
            not be `.` or `..`, and must not be shaped like an administration directory
            (`.<name>.locktmp`, in any letter case).
        timeout: Maximum seconds to wait before raising `LockTimeoutError`. Must be
            finite and non-negative; `0` makes a single attempt (there is no infinite
            wait).
        poll_interval: Mean seconds to sleep between contention retries (each sleep is
            jittered to between 0.5x and 1.5x so waiters do not poll in phase). Must be
            finite and non-negative.
        reclaim_dead: When `True` (default), automatically reclaim a lock whose owner
            is strictly proven dead on this machine and in this PID namespace (in this
            boot, or in an earlier boot when that namespace is the initial one or the
            platform has none), and prune guards of dead owners. Pass `False` for
            operator-only mode, which acts on no liveness inference (see Operator
            Recovery in the reference).
        make_parents: When `True`, create missing parent directories. Defaults to
            `False`, like the other `strif` file APIs, so a mistyped path or an
            unmounted share fails instead of silently yielding a private lock.
        instance_id: An id for the place or role this process runs as. Holders recorded
            under the same id in another boot or PID namespace count as dead and are
            reclaimed, so set one only when something other than this lock guarantees at
            most one live run per id. `None` (default) reads `STRIF_LOCK_INSTANCE_ID`
            (`LOCK_INSTANCE_ID_ENV`); unset or empty means no instance id. A blank id, or
            one holding an unexpanded `$(NAME)` or `${NAME}` reference, is rejected. The
            contract:
            https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md#instance-ids

    Returns:
        A `MkdirLock` handle bound to this acquisition's `(token, dev, ino)` and to the
        current process, whose `.release()` method releases only this acquisition.

    Raises:
        ValueError: If `lock_path` has an invalid name, `timeout` / `poll_interval`
            is non-finite or negative, or the instance id (argument or environment)
            is not 1 to 255 characters of text, is blank, or holds an unexpanded
            `$(NAME)` or `${NAME}` reference.
        FileNotFoundError: If the parent directory is missing and `make_parents` is
            `False`.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is an existing
            symlink, NTFS junction/reparse point, or regular file.
        LockTimeoutError: If the lock remains contended or unexpected past `timeout`.
            Its `holder_token` names the observed holder for operator recovery, and its
            `holder_state` says whether to retry later or escalate.
        PermissionError: On POSIX, if the lock cannot be staged or published for lack
            of permission (typically another user's lock or `.<name>.locktmp/`; all
            participants must run as the same user, or share a group with umask `002`
            on a setgid, non-sticky parent directory). Raised at once, without waiting,
            for another user's lock that this user may not replace or whose holder could
            not write into this waiter's `.<name>.locktmp/`.
        OSError: On other unrecoverable filesystem errors (e.g., `EROFS`, `ENOSPC`,
            `ENAMETOOLONG`).

    See Also:
        https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
        for design rationale and the `mkdir_lock/v1.0` format and protocol
        specification.
    """
    path = _validate_lock_path(lock_path)
    _validate_timing(timeout, poll_interval)
    own_instance_id = _resolve_instance_id(instance_id)
    if not path.parent.is_dir():
        if not make_parents:
            raise FileNotFoundError(
                errno.ENOENT,
                "lock parent directory does not exist (pass make_parents=True to create it)",
                str(path.parent),
            )
        path.parent.mkdir(parents=True, exist_ok=True)
    retention_s = timeout + _QUARANTINE_RETENTION_S
    deadline = time.monotonic() + timeout

    def _stage() -> tuple[str, Path, os.stat_result] | None:
        """
        Stage a record under a fresh token. Returns `None` if this call's own stage
        vanished while it was being built (pruned during a pause past the retention
        period) or its `mkdir()` reported `EEXIST` for a name only this call could
        have created (a retransmitted NFS `MKDIR`); the caller stages again. Only the
        steps that can see a vanished stage report one (`_StageVanishedError`); a
        flush error fails the acquisition whatever its class.
        """
        stage_token = _new_lock_token()
        try:
            stage_dir, stage_stat = _prepare_stage_dir(
                path, stage_token, instance_id=own_instance_id
            )
        except _StageVanishedError as vanished:
            if not path.parent.is_dir():
                raise vanished.error from None
            return None
        except PermissionError as exc:
            if sys.platform == "win32":
                raise
            raise _with_cross_user_hint(exc, f"cannot stage lock {path}") from exc
        return stage_token, stage_dir, stage_stat

    token = ""
    stage_dir: Path | None = None
    stage_stat: os.stat_result | None = None
    stage_consumed = False
    rename_attempted = False
    post_deadline_quarantine_retries = 0
    last_refresh_mono = time.monotonic()
    last_prune_mono: float | None = None
    last_denied: OSError | None = None
    denied_while_absent = False
    retried_after_absent = False
    reclaim_denied_logged = False
    reclaim_denied_token: str | None = None

    def _timeout_err(insp: _LockInspection | None) -> LockTimeoutError:
        if insp is None:
            insp = _inspect_lock_path(path)
        # Diagnostic only: tell the operator, and code through `holder_state`, whether the
        # holder is running here, was proven dead, or could not be proven dead.
        verdict = _judge_holder_at_timeout(insp, instance_id=own_instance_id)
        return LockTimeoutError(
            _format_timeout_message(
                path,
                timeout,
                insp,
                _probe_fs_now(path),
                verdict=verdict,
                reclaim_dead=reclaim_dead,
                reclaim_denied=insp.token is not None and insp.token == reclaim_denied_token,
                last_denied=last_denied,
            ),
            lock_path=path,
            holder_token=insp.token if insp.kind == "valid" else None,
            holder_state=_HOLDER_STATES[verdict],
        )

    def _finish(dev: int, ino: int) -> MkdirLock:
        nonlocal stage_consumed, rename_attempted
        stage_consumed = True
        lease = MkdirLock(
            lock_path=path,
            token=token,
            dev=dev,
            ino=ino,
            pid=os.getpid(),
            instance_id=own_instance_id,
        )
        try:
            _touch_dir_nofollow(path)
            _prune_expired_sidecars(
                path, retention_s, trust_dead=reclaim_dead, instance_id=own_instance_id
            )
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
                staged = _stage()
                if staged is None:
                    if time.monotonic() >= deadline:
                        raise _timeout_err(None) from None
                    continue
                token, stage_dir, stage_stat = staged
                last_refresh_mono = time.monotonic()
            elif (time.monotonic() - last_refresh_mono) >= _STAGE_REFRESH_INTERVAL_S:
                if not _touch_dir_nofollow(stage_dir):
                    stage_dir = None
                    stage_stat = None
                    rename_attempted = False
                    continue
                last_refresh_mono = time.monotonic()

            insp: _LockInspection | None = None
            try:
                rename_attempted = True
                _retry_win_permission(
                    functools.partial(os.rename, stage_dir, path), deadline=deadline
                )
            except FileNotFoundError:
                if stage_dir.exists():
                    rename_attempted = False
                    raise
                # Lost NFSv3 RENAME reply or pruned stage: did our rename commit?
                committed = _reconcile_lost_rename(path, token, stage_stat)
                if committed is not None:
                    return _finish(committed.dev, committed.ino)
                rename_attempted = False
                stage_dir = None
                stage_stat = None
                if time.monotonic() >= deadline:
                    raise _timeout_err(None) from None
                continue
            except NotADirectoryError:
                # A rename onto a non-directory cannot have committed: skip the cleanup.
                rename_attempted = False
                raise
            except OSError as exc:
                if isinstance(exc, FileExistsError) or exc.errno in {
                    errno.ENOTEMPTY,
                    errno.EEXIST,
                }:
                    rename_attempted = False
                elif isinstance(exc, PermissionError) and sys.platform == "win32":
                    win_insp = _inspect_lock_path(path)
                    if win_insp.kind == "not_a_dir":
                        rename_attempted = False
                        raise NotADirectoryError(f"{win_insp.detail}: {path}") from exc
                    msg = (
                        f"could not acquire lock {path} within {timeout:g}s "
                        f"(transient permission error: {exc})"
                    )
                    raise LockTimeoutError(
                        msg,
                        lock_path=path,
                        holder_token=win_insp.token,
                        holder_state=_HOLDER_STATES[
                            _judge_holder_at_timeout(win_insp, instance_id=own_instance_id)
                        ],
                    ) from exc
                elif _is_transient_denial(exc):
                    # POSIX decides contention by inspecting lock_path, not by errno: over
                    # SMB the server may report a contended rename as EACCES or EBUSY.
                    insp = _inspect_lock_path(path)
                    if (
                        insp.kind == "valid"
                        and insp.token == token
                        and (
                            stage_stat.st_ino == 0
                            or (insp.dev, insp.ino) == (stage_stat.st_dev, stage_stat.st_ino)
                        )
                    ):
                        return _finish(insp.dev, insp.ino)
                    rename_attempted = False
                    if insp.kind == "absent":
                        if denied_while_absent:
                            if not isinstance(exc, PermissionError):
                                raise
                            raise _with_cross_user_hint(exc, f"cannot publish lock {path}") from exc
                        denied_while_absent = True
                        continue
                    if isinstance(exc, PermissionError) and _is_other_users_lock(
                        insp, stage_stat.st_uid
                    ):
                        # Another user's lock that this user may not replace (a sticky
                        # directory, or no shared group). Waiting could never succeed, and
                        # our .<name>.locktmp/ could block that holder's release, so fail
                        # now; the finally block below removes the stage and .locktmp/.
                        raise _with_cross_user_hint(
                            exc, f"cannot publish lock {path}: it belongs to uid {insp.uid}"
                        ) from exc
                    last_denied = exc
                else:
                    # Leave rename_attempted=True so outer BaseException cleanup reconciles
                    # ambiguous post-rename errors (e.g. EIO) against our exact (token, dev, ino).
                    raise
            else:
                return _finish(stage_stat.st_dev, stage_stat.st_ino)

            denied_while_absent = False
            if insp is None:
                insp = _inspect_lock_path(path)
            if insp.kind == "absent":
                if time.monotonic() >= deadline:
                    raise _timeout_err(insp) from None
                if not retried_after_absent:
                    # A real gap between a release and the next acquisition: retry at once.
                    retried_after_absent = True
                    continue
                # Absent again right after a refused rename: likely a cached negative
                # lookup (NFSv4 trusts it until the directory's attributes expire), so
                # fall through to the normal jittered sleep instead of spinning.
            else:
                retried_after_absent = False
            if (
                sys.platform != "win32"
                and insp.kind == "valid"
                and _is_other_users_lock(insp, stage_stat.st_uid)
                and _locktmp_shuts_out_holder(path, insp)
            ):
                # Another user's lock, and that user could not write into our
                # .<name>.locktmp/: waiting here would block its holder's release, so fail
                # now; the finally block below removes the stage and .locktmp/.
                raise PermissionError(
                    errno.EACCES,
                    f"cannot wait for lock {path}: it belongs to uid {insp.uid}, who could not "
                    f"release it while this process waits ({_CROSS_USER_HINT})",
                    str(_locktmp_dir(path)),
                )
            if insp.kind == "not_a_dir":
                raise NotADirectoryError(f"{insp.detail}: {path}")
            if insp.kind == "unexpected":
                log.debug("Refusing to reclaim lock path %s: %s", path, insp.detail)
            elif (
                reclaim_dead
                and insp.owner is not None
                and _probe_owner_liveness(insp.owner, instance_id=own_instance_id) is False
            ):
                outcome = _quarantine_dead_lock(
                    path,
                    insp,
                    instance_id=own_instance_id,
                    deadline=deadline,
                    own_uid=stage_stat.st_uid,
                )
                if outcome == "failed":
                    now = time.monotonic()
                    if (
                        last_prune_mono is None
                        or (now - last_prune_mono) >= _CONTENTION_PRUNE_INTERVAL_S
                    ):
                        pruned_any = _prune_expired_sidecars(
                            path,
                            retention_s,
                            exclude_names=frozenset({stage_dir.name}),
                            trust_dead=True,
                            instance_id=own_instance_id,
                        )
                        last_prune_mono = now
                        if pruned_any:
                            outcome = _quarantine_dead_lock(
                                path,
                                insp,
                                instance_id=own_instance_id,
                                deadline=deadline,
                                own_uid=stage_stat.st_uid,
                            )
                if outcome == "denied":
                    reclaim_denied_token = insp.token
                if outcome == "denied" and not reclaim_denied_logged:
                    reclaim_denied_logged = True
                    log.warning(
                        "Cannot reclaim lock %s from dead owner pid=%s: permission denied (%s)",
                        path,
                        insp.owner.get("pid"),
                        _CROSS_USER_HINT,
                    )
                if outcome == "quarantined":
                    if time.monotonic() < deadline:
                        continue
                    if post_deadline_quarantine_retries < 1:
                        post_deadline_quarantine_retries += 1
                        continue

            if time.monotonic() >= deadline:
                raise _timeout_err(insp) from None
            remaining = deadline - time.monotonic()
            if remaining > 0 and poll_interval > 0:
                time.sleep(min(poll_interval * random.uniform(0.5, 1.5), remaining))
    except BaseException as exc:
        if rename_attempted and stage_stat is not None:
            # The rename may have committed. Release exactly our (token, dev, ino), retrying a
            # bounded number of times so that one inconclusive read cannot strand the lock.
            cleanup_error: OSError | None = None
            for attempt in range(_RECONCILE_ATTEMPTS):
                try:
                    _release_checked(
                        path,
                        token=token,
                        expected_dev=stage_stat.st_dev if stage_stat.st_ino != 0 else None,
                        expected_ino=stage_stat.st_ino if stage_stat.st_ino != 0 else None,
                        instance_id=own_instance_id,
                    )
                    cleanup_error = None
                    break
                except OSError as release_exc:
                    cleanup_error = release_exc
                    if attempt + 1 < _RECONCILE_ATTEMPTS:
                        time.sleep(_RECONCILE_POLL_S)
            if cleanup_error is not None:
                note = (
                    f"lock {path} may still hold this process's record (token={token}): "
                    f"other processes wait until this process exits, or until "
                    f"release_mkdir_lock({str(path)!r}, token={token!r}) releases it"
                )
                log.warning("Could not undo a failed acquisition: %s (%s)", note, cleanup_error)
                exc.add_note(note)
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
    token: str,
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
    return insp.token == token


def release_mkdir_lock(
    lock_path: str | os.PathLike[str], *, token: str, instance_id: str | None = None
) -> bool:
    """
    Release the acquisition of `lock_path` identified by `token`, via a guarded,
    token-verified atomic rename and cleanup.

    `MkdirLock.release()` does the same, also bound to the lock directory's inode. Call
    this directly only for a deliberate cross-process release, such as operator recovery:
    read `token` from `<lock_path>/lock_info.json` (or from
    `LockTimeoutError.holder_token`), confirm that the holder process is no longer
    running, then release it. A token that no longer matches the lock at `lock_path`
    releases nothing, so a lock that changed hands after it was inspected is never
    removed.

    Every release publishes a `guard-<id>` hazard pointer inside `.<name>.locktmp/`
    before its final identity check, refreshes `lock_path`'s mtime, renames atomically
    into the deterministic tombstone `.<name>.locktmp/stale-<token>`, immediately
    detaches and removes the tombstone via `clean-<id>` when no other guard protects
    that token, and removes `.<name>.locktmp/` if empty. Normal uncontended releases
    leave zero files or directories on disk while preventing delayed cross-process
    releases from displacing a successor.

    Args:
        lock_path: Directory lock path to release.
        token: The acquisition token to release (required).
        instance_id: The instance id recorded in the release's guard, as for
            `acquire_mkdir_lock()`; `None` (default) reads `STRIF_LOCK_INSTANCE_ID`. It
            is only recorded in that guard: a release judges no holder's liveness.

    Returns:
        `True` if this call released the acquisition; `False` if `lock_path` no longer
        holds it (it is absent, or holds a different token).

    Raises:
        ValueError: If `lock_path` has an invalid name, `token` is not a valid
            lock token, or the instance id is invalid.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is a symlink,
            reparse point, or non-directory.
        PermissionError: On POSIX, if another user's lock or `.<name>.locktmp/` blocks
            the release for longer than the bounded retry of `EACCES`/`EPERM`.
        OSError: On other filesystem failures (e.g., `EIO`, `EROFS`, `ESTALE`), a
            same-inode directory with a missing or corrupt `lock_info.json`, or a
            `.<name>.locktmp/` that vanished while the lock was still held. The lock
            may still be held; retrying is safe.

    See Also:
        https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
        for design rationale and the `mkdir_lock/v1.0` format and protocol
        specification.
    """
    path = _validate_lock_path(lock_path)
    if not _is_valid_token(token):
        raise ValueError(f"invalid lock token: {token!r}")
    return _release_checked(
        path,
        token=token,
        expected_dev=None,
        expected_ino=None,
        instance_id=_resolve_instance_id(instance_id),
    )


def _release_checked(
    path: Path,
    *,
    token: str,
    expected_dev: int | None,
    expected_ino: int | None,
    instance_id: str | None,
) -> bool:
    """`_release_mkdir_lock()` with the cross-user hint added to a POSIX `PermissionError`."""
    try:
        return _release_mkdir_lock(
            path,
            token=token,
            expected_dev=expected_dev,
            expected_ino=expected_ino,
            instance_id=instance_id,
        )
    except PermissionError as exc:
        if sys.platform == "win32":
            raise
        raise _with_cross_user_hint(exc, f"cannot release lock {path}") from exc


def _is_own_tombstone(tombstone: Path, token: str, bound_dev: int, bound_ino: int) -> bool:
    """
    Return `True` if `stale-<token>` holds this acquisition's directory, i.e. a release
    rename that reported `ENOENT` (a lost NFS `RENAME` reply) had in fact committed.
    """
    insp = _inspect_lock_path(tombstone, raise_on_error=True)
    return (
        insp.kind == "valid"
        and insp.token == token
        and (bound_ino == 0 or (insp.dev, insp.ino) == (bound_dev, bound_ino))
    )


def _release_mkdir_lock(
    path: Path,
    *,
    token: str,
    expected_dev: int | None,
    expected_ino: int | None,
    instance_id: str | None,
) -> bool:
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
        bound_dev = expected_dev if expected_dev is not None else insp.dev
        bound_ino = expected_ino if expected_ino is not None else insp.ino

        def _still_ours(cur: _LockInspection) -> bool:
            return _check_release_inspection(
                path,
                cur,
                token=token,
                expected_dev=bound_dev if bound_ino != 0 else expected_dev,
                expected_ino=bound_ino if bound_ino != 0 else expected_ino,
            )

        locktmp = _locktmp_dir(path)
        tombstone = locktmp / f"stale-{token}"
        # EACCES, EPERM, and EBUSY may last only a moment (an SMB server refusing a rename
        # while a waiter has a file open below the lock, or another user's short-lived
        # .<name>.locktmp/), so the guard publication and the rename are retried with a
        # fresh inspection until `effective_deadline` before the error is raised.
        guard_path: Path | None = None
        while guard_path is None:
            try:
                guard_path = _publish_reclaim_guard(
                    path, token, instance_id=instance_id, raise_on_error=True
                )
            except OSError as exc:
                if not _is_transient_denial(exc) or time.monotonic() >= effective_deadline:
                    raise
                if not _still_ours(_inspect_lock_path(path, raise_on_error=True)):
                    return False
                time.sleep(_WIN_RETRY_POLL_S)
        try:
            while True:
                try:
                    cur_insp = _inspect_lock_path(path, raise_on_error=True)
                    if not _still_ours(cur_insp):
                        return False
                    refresh = _refresh_verified_dead_dir_mtime(path, cur_insp, raise_on_error=True)
                    if refresh != "ok":
                        return False
                    os.rename(path, tombstone)
                except FileNotFoundError:
                    # Either lock_path vanished (released or reclaimed elsewhere, or our own
                    # rename committed and only its reply was lost, as over NFSv3), or
                    # .<name>.locktmp/ was removed under this release.
                    if _still_ours(_inspect_lock_path(path, raise_on_error=True)):
                        raise OSError(
                            f"lock administration directory {locktmp} vanished during "
                            f"release; lock {path} is still held (retry the release)"
                        ) from None
                    if not _is_own_tombstone(tombstone, token, bound_dev, bound_ino):
                        return False
                    # Our rename committed: finish the cleanup below and report the release.
                except OSError as exc:
                    if _is_transient_denial(exc):
                        if (remaining := effective_deadline - time.monotonic()) <= 0:
                            raise
                        time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                        continue
                    if not isinstance(exc, FileExistsError) and exc.errno not in {
                        errno.ENOTEMPTY,
                        errno.EEXIST,
                    }:
                        raise
                    post_insp = _inspect_lock_path(path, raise_on_error=True)
                    still_same = (
                        post_insp.kind == "valid"
                        and post_insp.token == token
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
            # The freshly touched tombstone's mtime is the filesystem's current time, so an
            # invalid guard older than the retention period cannot block this cleanup.
            try:
                invalid_cutoff_s: float | None = (
                    os.lstat(tombstone).st_mtime - _QUARANTINE_RETENTION_S
                )
            except OSError:
                invalid_cutoff_s = None
            # While still holding our guard, remove the tombstone immediately if no other
            # guard protects this token; otherwise retain it so delayed concurrent releasers
            # or reclaimers collide atomically on stale-<token>. A release acts on no
            # liveness inference: even a guard whose owner looks dead keeps the tombstone,
            # which retention pruning removes later.
            block_all, blocked_tokens = _scan_reclaim_guards(
                path,
                exclude_names=frozenset({guard_path.name}),
                trust_dead=False,
                instance_id=instance_id,
                invalid_cutoff_s=invalid_cutoff_s,
            )
            if not block_all and token not in blocked_tokens:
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
    make_parents: bool = False,
    instance_id: str | None = None,
) -> Generator[MkdirLock, None, None]:
    """
    Hold an exclusive advisory directory lock at `lock_path` for the `with` block.

    Designed for local filesystems, NFSv3/v4, and SMB (see the reference for what has
    been verified live), and pairs cleanly with `atomic_write_text()` /
    `atomic_output_file()` for serialized read-modify-write updates. Every process
    sharing a lock must run as the same user, or share a group with umask `002` on a
    setgid, non-sticky parent directory.

    Example:

    ```python
    with mkdir_lock("/shared/state.lock", timeout=10.0):
        data = read_state()
        atomic_write_text("/shared/state.json", next_state(data))
    ```

    Yields the bound `MkdirLock` (for its `token` or `lock_path`); the `with` block
    releases it. Calling its `release()` inside the block ends the critical section
    early, and the block then skips its own release. The lock belongs to the acquiring
    process: if a forked child unwinds the block, the child skips the release and the
    parent's lock stays held.

    Args:
        lock_path: Target directory path representing the mutex.
        timeout: Maximum seconds to wait before raising `LockTimeoutError`.
        poll_interval: Mean seconds to sleep between contention retries.
        reclaim_dead: Whether to automatically reclaim locks of owners strictly proven
            dead on this machine (default `True`). Pass `False` to fail closed without
            acting on any liveness inference.
        make_parents: Whether to create missing parent directories (default `False`).
        instance_id: An id whose holders in another boot or PID namespace are reclaimed,
            for deployments where something other than this lock guarantees at most one
            live run per id (see `acquire_mkdir_lock()`). `None` (default) reads
            `STRIF_LOCK_INSTANCE_ID`.

    Raises:
        ValueError: On invalid `lock_path`, `timeout`, `poll_interval`, or instance id.
        FileNotFoundError: If the parent directory is missing and `make_parents` is
            `False`.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is an existing
            symlink, NTFS junction/reparse point, or regular file.
        LockTimeoutError: If acquisition times out.
        LockLostError: On a normal exit from the block, if the lock was no longer held
            by this acquisition (released or reclaimed by another process, or removed
            by hand), so the critical section may not have been exclusive.
        OSError: On unrecoverable filesystem errors during acquisition, or during
            release after a normal exit from the block (so a stranded lock is never
            silently hidden). When the block itself raised, a release error or a lost
            lock is logged as a warning and the block's exception propagates.

    See Also:
        https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md
        for design rationale and the `mkdir_lock/v1.0` format and protocol
        specification.
    """
    lease = acquire_mkdir_lock(
        lock_path,
        timeout=timeout,
        poll_interval=poll_interval,
        reclaim_dead=reclaim_dead,
        make_parents=make_parents,
        instance_id=instance_id,
    )
    lost_message = (
        f"lock {lease.lock_path} was no longer held by this acquisition at release "
        f"(token={lease.token}): another process released or reclaimed it, or it was "
        f"removed by hand, so the critical section may not have been exclusive"
    )
    try:
        yield lease
    except BaseException:
        if os.getpid() == lease.pid and not lease.released:
            try:
                released = lease.release()
            except OSError as exc:
                log.warning(
                    "Failed to release directory lock %s after body exception: %s",
                    lease.lock_path,
                    exc,
                    exc_info=True,
                )
            else:
                if not released:
                    log.warning("%s", lost_message)
        raise
    if os.getpid() != lease.pid or lease.released:
        return
    if not lease.release():
        raise LockLostError(lost_message, lock_path=lease.lock_path, token=lease.token)
