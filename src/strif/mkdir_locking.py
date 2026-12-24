"""
Zero-dependency, cross-platform advisory directory mutex (`mkdir_lock/v1.0`).

Designed for everyday lower-bandwidth cross-process file locking in CLIs, developer tools,
and coding-agent apps, where local disks and virtualized or network-backed mounts
(VM/container volumes, SMB, FAT/exFAT, default-option NFSv3/v4) routinely sit behind
ordinary user paths. For hot local state, prefer SQLite (WAL mode), another transactional
database, or a single-writer daemon; for dedicated host-local regular files, kernel
advisory locks (`filelock.FileLock`) are faster.

`mkdir_lock()` (or `acquire_mkdir_lock()` with `MkdirLock.release()`) holds an exclusive
lock at a directory path without OS advisory locks (`flock`/`fcntl`/`LockFileEx`).
Acquirers stage `.<name>.locktmp/stage-<token>/owner-<token>.json`, flush it by default
(`fsync=True`), publish it to `lock_path` in one atomic `os.rename()`, and remove
`.<name>.locktmp/` whenever empty (zero unlocked clutter). Releases and dead-owner
reclaims retire only `owner-<token>.json` into `.<name>.locktmp/retire-<attempt_id>.json`
(falling back to direct token-safe `unlink` if `.locktmp` cannot be created on a full or
inaccessible filesystem), remove `<lock>` when empty, and unlink the receipt—eliminating
ABA races by construction with zero tombstones or hazard guards.

Locks held by a process proven dead on this machine (host name and keyed machine ID) and
in this PID namespace (in this boot, or—on verified local filesystems on macOS and Linux's
initial PID namespace when the token predates this boot—in an earlier boot) are reclaimed
when `reclaim_dead=True`; anything live, remote, or ambiguous fails closed. Pass
`reclaim_dead=False` for Git-style operator-only mode.

Contract in brief (full specification in the reference below):

- Every process sharing a lock runs as the same user, or shares a group with umask `002`
  on a setgid, non-sticky parent directory (or an equivalent POSIX/NFSv4 ACL).
- Machines sharing a lock directory have unique machine IDs (`/etc/machine-id`, the macOS
  hardware UUID, or the Windows `MachineGuid`; only a keyed hash is recorded), or pass
  `reclaim_dead=False`, which acts on no liveness inference. Cold-booted Linux and macOS
  VM/container clones with distinct kernel `boot_id` UUIDs fail closed on shared mounts
  (including `9p` and FUSE); Windows VMs (which lack a kernel boot UUID) and live
  RAM-snapshot-cloned VMs or `CRIU` restores sharing a mount under the same `boot_id`
  require unique machine IDs (or hostnames) or `reclaim_dead=False`. Hostname and machine
  ID are read live on each acquire/reclaim probe so processes running before a snapshot
  pick up rotated identities immediately.
- `fsync` defaults to `True` so a power cut on delayed-allocation filesystems (such as
  ext4) leaves a complete, reboot-recoverable owner record rather than a zero-length
  wedge (~1–2 ms on local SSDs); pass `fsync=False` to opt out in fast try-lock loops.
- The lock belongs to the acquiring process: it is not reentrant, and a forked child
  neither holds nor releases it (even across PID-1 collisions in nested PID namespaces).
- The parent directory must exist unless `make_parents=True`.
- The library exclusively owns `lock_path`, `<lock_path>/owner-<token>.json`, and
  `.<name>.locktmp/`; never create, edit, or delete entries there by hand. Operators
  release a stuck lock with `release_mkdir_lock(lock_path, token=...)`.
- Not for object-store FUSE mounts (`gcsfuse`, `s3fs`, `rclone mount`) or SFTP FUSE mounts
  (`sshfs`), which lack atomic directory rename or POSIX status/cache guarantees.

Design rationale, the `mkdir_lock/v1.0` specification, semantics and limits, and the
verification boundary:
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
import re
import secrets
import socket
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
    "LOCK_OWNER_FILE_PREFIX",
    "LOCK_FORMAT_VERSION",
    "LockHolderState",
    "LockLostError",
    "LockTimeoutError",
    "MkdirLock",
    "acquire_mkdir_lock",
    "release_mkdir_lock",
    "mkdir_lock",
)

log = logging.getLogger(__name__)

DEFAULT_LOCK_TIMEOUT_S: float = 30.0
"""Default maximum seconds to wait for lock acquisition before raising `LockTimeoutError`."""

DEFAULT_LOCK_POLL_INTERVAL_S: float = 0.05
"""Default seconds to sleep between contention retries."""

LOCK_OWNER_FILE_PREFIX: str = "owner-"
"""Filename prefix of the token-named owner record `<lock>/owner-<token>.json`."""

LOCK_FORMAT_VERSION: str = "mkdir_lock/v1.0"
"""Self-identifying wire format version for `owner-<token>.json` records (Spec v1.0)."""

_SIDECAR_RETENTION_S = 300.0
"""Minimum seconds to retain abandoned sidecars inside `.<name>.locktmp/` before pruning."""

_LOCK_FORMAT_MAJOR = 1
_LOCK_FORMAT_RE = re.compile(r"^mkdir_lock/v([1-9][0-9]{0,8})\.([0-9]{1,9})$")
_MAX_TEXT_FIELD_CHARS = 255
# Fixed code-point ban so the text rule never depends on the interpreter's Unicode database:
# C0 controls, DEL and C1 controls, surrogates, line/paragraph separators, and bidi controls.
_FORBIDDEN_TEXT_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)
_WINDOWS_RESERVED_NAME_RE = re.compile(
    r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]) *(?:\.|$)",
    re.IGNORECASE,
)
_REQUIRED_OWNER_KEYS = frozenset({"host", "pid"})
_OPTIONAL_OWNER_TEXT_KEYS = ("machine_id", "boot_id", "pidns", "timens")
_UNKNOWN_HOST_FALLBACK = "(none)"

_LOCKTMP_SUFFIX = ".locktmp"
# Case-insensitive volumes treat `.x.LOCKTMP` as `.x.locktmp`, so the reserved suffix is
# matched after folding case: ASCII letters plus U+212A KELVIN SIGN.
_LOCKTMP_CASE_FOLD = str.maketrans(
    {**{chr(cp): chr(cp + 32) for cp in range(ord("A"), ord("Z") + 1)}, "\u212a": "k"}
)
_LOCKTMP_RACE_RETRIES = 64
_UNSUPPORTED_FORMAT_DETAIL = "unsupported lock format"
_LOCKTMP_RACE_ERRNOS = frozenset({errno.ENOENT, errno.EINVAL, errno.ESTALE})
_NOFOLLOW_ERRNOS: frozenset[int] = frozenset(
    e for e in (errno.ELOOP, errno.EMLINK, getattr(errno, "EFTYPE", None)) if e is not None
)
_NOFOLLOW_OR_NONREG_ERRNOS: frozenset[int] = _NOFOLLOW_ERRNOS | frozenset(
    {errno.ENOTDIR, errno.EISDIR}
)
_MAX_PRUNE_CANDIDATES_PER_ACQUIRE = 64
_MAX_PRUNE_EXPIRED_ATTEMPT_MULTIPLIER = 4
_MAX_PRUNE_SCAN_MULTIPLIER = 16
_MAX_LAST_PRUNE_ENTRIES = 4096
_LOCK_DIR_MODE = 0o775
_STAGE_REFRESH_INTERVAL_S = _SIDECAR_RETENTION_S / 4.0
_WIN_RETRY_S = 1.0
_WIN_RETRY_POLL_S = 0.01
# Linux SMB mounts cache attributes for 1 s by default (`actimeo=1`), so a false
# "not a directory" can last that long.
_SMB_NOT_A_DIR_RECHECK_S = 2.0

# How often release looks again, each time with a refreshed view, before it reports a loss.
_LOSS_RECHECKS = 2

# How long a Linux SMB mount may refuse to publish a free lock before that is a permission error.
_SMB_DENIED_GRACE_S = 2.0
# On Linux SMB, killing a process while it opens a file can leave the file open on the server
# until the share is unmounted, and an open record can refuse the rename that releases the
# lock. Each process therefore reads a record only once, and a waiter does not read it at once.
_SMB_READ_DELAY_S = 2.0
_SMB_MAX_REMEMBERED_RECORDS = 256
# Failed uses of `.<name>.locktmp` before a check for a phantom; ordinary races end sooner.
_SMB_PHANTOM_AFTER_RETRIES = 4
# Such a leaked handle blocks the rename that releases the lock until the server gives up on
# it (35 s on Samba). The slowest release measured with such a handle took 43 s.
_SMB_LEAKED_HANDLE_WAIT_S = 60.0
_WIN_DELETE_PENDING_RETRIES = 5
_INSPECT_TRANSITION_RETRIES = 4
_MAX_OWNER_BYTES = 65_536

_BASE36_CHARS = "0123456789abcdefghijklmnopqrstuvwxyz"
_TOKEN_RAND_BITS = 96
_GENERATED_TOKEN_PAT = r"[0-9]{8}T[0-9]{6}Z-[0-9]{6}-[0-9a-z]{1,24}"
_GENERATED_TOKEN_RE = re.compile(rf"^{_GENERATED_TOKEN_PAT}$")
_OWNER_FILE_RE = re.compile(rf"^{re.escape(LOCK_OWNER_FILE_PREFIX)}({_GENERATED_TOKEN_PAT})\.json$")
_STAGE_ENTRY_RE = re.compile(rf"^stage-({_GENERATED_TOKEN_PAT})$")
_RETIRE_ENTRY_RE = re.compile(rf"^retire-({_GENERATED_TOKEN_PAT})\.json$")
_CLEAN_ENTRY_RE = re.compile(rf"^clean-({_GENERATED_TOKEN_PAT})$")
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_ACL_XATTR_NAMES = frozenset(
    {
        "system.posix_acl_access",
        "system.posix_acl_default",
        "system.nfs4_acl",
    }
)

# Process-local fork generation token and per-path release serialization locks.
# Reentrant locks ensure signal handlers on the same thread never deadlock, and rotating
# `_fork_generation` in forked children prevents inherited handles from releasing the
# parent's lock even when a PID-1 process forks into a new PID namespace (child PID == 1).
_fork_generation: object = object()
_release_locks_pid: int = os.getpid()
_release_locks_guard = threading.RLock()
_RELEASE_LOCKS: dict[str, tuple[threading.RLock, int]] = {}
_last_prune_pid: int = os.getpid()
_last_prune_guard = threading.RLock()
_LAST_PRUNE_MONO: dict[tuple[str, object, int], float] = {}


def _clear_identity_cache() -> None:
    """Clear the per-process constant identity snapshot cache."""
    global _self_identity_cache
    _self_identity_cache = None


def _after_fork_in_child() -> None:
    """
    Rotate `_fork_generation` and reset process-local caches and locks in a forked child.

    Rotating `_fork_generation` invalidates inherited `MkdirLock` handles even under
    numeric PID collisions (PID 1 forking into a nested PID namespace). Fresh release
    and prune locks ensure a lock held by another thread at `fork()` time never deadlocks
    in the child, and clearing `_self_identity_cache` forces the child to recompute its
    own PID, namespace, and start-time identity.
    """
    global _fork_generation, _release_locks_guard, _release_locks_pid
    global _last_prune_guard, _last_prune_pid
    _fork_generation = object()
    _release_locks_guard = threading.RLock()
    _RELEASE_LOCKS.clear()
    _release_locks_pid = os.getpid()
    _last_prune_guard = threading.RLock()
    _LAST_PRUNE_MONO.clear()
    _last_prune_pid = os.getpid()
    _clear_identity_cache()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork_in_child)

_CROSS_USER_HINT = (
    "every process sharing a lock must run as the same user, or share a group with "
    "umask 002 on a setgid, non-sticky parent directory"
)
_REFERENCE_URL = "https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md"

_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)

# Scoped process-liveness constants (Linux / macOS / Windows).
_CREATE_TIME_TOLERANCE_S = 1.0
_BOOT_FALLBACK_TOLERANCE_S = 5
_EARLIER_BOOT_MARGIN_S = 60.0
_BOOT_PREFIX = "boot:"
# Case-insensitive hyphenated RFC 4122 UUID for exact kernel boot IDs (Linux / macOS).
_EXACT_BOOT_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
# Generic node names shared by unrelated machines (never qualify for earlier-boot proof).
_GENERIC_HOST_NAMES = frozenset(
    {"localhost", "localhost.localdomain", "localhost6", "localhost6.localdomain6", "(none)"}
)
# Strict allow-lists of verified local, non-shared filesystems for earlier-boot reclaim (Rule 6.2).
# Shared/virtualized mounts (NFS, SMB/CIFS, FUSE, virtiofs, 9p, overlayfs, Ceph, etc.) are excluded.
_LINUX_LOCAL_FS_MAGICS: frozenset[int] = frozenset(
    {
        0xEF53,  # ext2 / ext3 / ext4
        0x58465342,  # xfs
        0x9123683E,  # btrfs
        0x01021994,  # tmpfs
        0x2FC12FC1,  # zfs
        0xF2F52010,  # f2fs
        0xCA451A4E,  # bcachefs
        0x52654973,  # reiserfs
        0x3153464A,  # jfs
        0x3434,  # nilfs2
        0x42535041,  # apfs
    }
)
# Matching Linux `/proc/self/mountinfo` filesystem type allow-list (Rule 6.2).
# Passthrough filesystems such as `9p` (`v9fs`) forward the host server's `statfs.f_type`
# (e.g. `EXT4_SUPER_MAGIC`), so Linux must verify BOTH `statfs` magic AND mount `fstype`.
_LINUX_LOCAL_FSTYPES: frozenset[str] = frozenset(
    {
        "ext2",
        "ext3",
        "ext4",
        "xfs",
        "btrfs",
        "tmpfs",
        "zfs",
        "f2fs",
        "bcachefs",
        "reiserfs",
        "jfs",
        "nilfs2",
        "apfs",
    }
)
# Linux CIFS/SMB kernel magics where `cifs_rename2` maps transient SMB2
# `STATUS_SHARING_VIOLATION` / `STATUS_DELETE_PENDING` collisions to `EIO`.
_LINUX_SMB_FS_MAGICS: frozenset[int] = frozenset(
    {
        0x517B,  # SMB_SUPER_MAGIC
        0xFF534D42,  # CIFS_SUPER_MAGIC
        0xFE534D42,  # SMB2_SUPER_MAGIC
    }
)
_MACOS_MNT_LOCAL = 0x0000_1000
_MACOS_STATFS64_SIZE = 2168
_MACOS_STATFS64_FLAGS_OFFSET = 64
_MACOS_STATFS64_FSTYPE_OFFSET = 72
_MACOS_STATFS64_FSTYPE_LEN = 16
_MACOS_LOCAL_FS_TYPES: frozenset[bytes] = frozenset(
    {b"apfs", b"hfs", b"ufs", b"msdos", b"exfat", b"tmpfs"}
)
_WIN_DRIVE_FIXED = 3
_WIN_ERROR_DIR_NOT_EMPTY = 145
_SPACE_EXHAUSTED_ERRNOS: frozenset[int] = frozenset(
    e for e in (errno.ENOSPC, getattr(errno, "EDQUOT", None)) if e is not None
)
_LOCKTMP_FALLBACK_ERRNOS: frozenset[int] = _SPACE_EXHAUSTED_ERRNOS | frozenset(
    {errno.EACCES, errno.EPERM}
)
_MAX_POSIX_PID = 0x7FFF_FFFF
_MAX_WIN_PID = 0xFFFF_FFFF
_MAX_START_TICKS = 0xFFFF_FFFF_FFFF_FFFF
# Fixed inode number for Linux's initial PID namespace (PROC_PID_INIT_INO / PID_NS_INIT_INO).
_INITIAL_PIDNS = f"pid:[{0xEFFFFFFC}]"
# Sentinel returned by `_local_timens()` when Linux reports ENOENT (kernel < 5.6, no timens).
_TIMENS_UNSUPPORTED = ""
_LINUX_BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
_LINUX_PROC_PATH = Path("/proc")
_LINUX_MOUNTINFO_PATH = Path("/proc/self/mountinfo")
_MOUNTINFO_OCTAL_RE = re.compile(r"\\([0-7]{3})")

# Keyed machine_id derivation (HMAC-SHA256 truncated to 32 lowercase hex digits).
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

# Windows OpenProcess / WaitForSingleObject / CreateFileW / FlushFileBuffers / FILETIME constants.
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_SYNCHRONIZE = 0x0010_0000
_WIN_WAIT_OBJECT_0 = 0x0000_0000
_WIN_GENERIC_READ = 0x8000_0000
_WIN_FILE_SHARE_ALL = 0x0000_0001 | 0x0000_0002 | 0x0000_0004
_WIN_OPEN_EXISTING = 3
_WIN_FILE_FLAG_OPEN_REPARSE_POINT = 0x0020_0000
_WIN_FILE_FLAG_BACKUP_SEMANTICS = 0x0200_0000
_WIN_FILE_ATTRIBUTE_DIRECTORY = 0x0000_0010
_WIN_ERROR_INVALID_FUNCTION = 1
_WIN_ERROR_FILE_NOT_FOUND = 2
_WIN_ERROR_PATH_NOT_FOUND = 3
_WIN_ERROR_ACCESS_DENIED = 5
_WIN_ERROR_SHARING_VIOLATION = 32
_WIN_ERROR_NOT_SUPPORTED = 50
_WIN_ERROR_INVALID_PARAMETER = 87
_WIN_STILL_ACTIVE = 259
_WIN_FILETIME_TICKS_PER_S = 10_000_000.0
_WIN_EPOCH_OFFSET_S = 11644473600.0

_T = TypeVar("_T")
_EMPTY_NAMES: frozenset[str] = frozenset()


def _owner_filename(token: str) -> str:
    """Return the token-named owner record filename `owner-<token>.json`."""
    return f"{LOCK_OWNER_FILE_PREFIX}{token}.json"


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


def _parse_token_timestamp_utc(token: str) -> float | None:
    """Parse the UTC Unix timestamp embedded in a normative lock token, or `None`."""
    if not _is_valid_token(token):
        return None
    try:
        dt = datetime.strptime(token[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        usec = int(token[17:23])
    except ValueError:
        return None
    return dt.timestamp() + usec / 1_000_000.0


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
        libc.gethostuuid.argtypes = [ct.c_void_p, ct.c_void_p]
        libc.gethostuuid.restype = ct.c_int
        return libc
    except (OSError, AttributeError, TypeError):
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
        k32.WaitForSingleObject.argtypes = [ct.c_void_p, ct.c_uint32]
        k32.WaitForSingleObject.restype = ct.c_uint32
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
        k32.CreateFileW.argtypes = [
            ct.c_wchar_p,
            ct.c_uint32,
            ct.c_uint32,
            ct.c_void_p,
            ct.c_uint32,
            ct.c_uint32,
            ct.c_void_p,
        ]
        k32.CreateFileW.restype = ct.c_void_p
        k32.GetFileInformationByHandle.argtypes = [ct.c_void_p, ct.c_void_p]
        k32.GetFileInformationByHandle.restype = ct.c_int
        k32.ReadFile.argtypes = [
            ct.c_void_p,
            ct.c_void_p,
            ct.c_uint32,
            c_uint32_p,
            ct.c_void_p,
        ]
        k32.ReadFile.restype = ct.c_int
        k32.CloseHandle.argtypes = [ct.c_void_p]
        k32.CloseHandle.restype = ct.c_int
        k32.FlushFileBuffers.argtypes = [ct.c_void_p]
        k32.FlushFileBuffers.restype = ct.c_int
        if hasattr(k32, "GetDriveTypeW"):
            k32.GetDriveTypeW.argtypes = [ct.c_wchar_p]
            k32.GetDriveTypeW.restype = ct.c_uint32
        return k32
    except (OSError, AttributeError, TypeError):
        return None


@functools.lru_cache(maxsize=1)
def _win_by_handle_file_info_cls() -> Any:
    """Lazily define Win32 `BY_HANDLE_FILE_INFORMATION` (52 bytes, 4-byte aligned DWORDs)."""
    ct = _import_ctypes()
    assert ct is not None

    class _ByHandleFileInformation(ct.Structure):
        _fields_: list[tuple[str, Any]] = [
            ("dwFileAttributes", ct.c_uint32),
            ("ftCreationTime_low", ct.c_uint32),
            ("ftCreationTime_high", ct.c_uint32),
            ("ftLastAccessTime_low", ct.c_uint32),
            ("ftLastAccessTime_high", ct.c_uint32),
            ("ftLastWriteTime_low", ct.c_uint32),
            ("ftLastWriteTime_high", ct.c_uint32),
            ("dwVolumeSerialNumber", ct.c_uint32),
            ("nFileSizeHigh", ct.c_uint32),
            ("nFileSizeLow", ct.c_uint32),
            ("nNumberOfLinks", ct.c_uint32),
            ("nFileIndexHigh", ct.c_uint32),
            ("nFileIndexLow", ct.c_uint32),
        ]

    return _ByHandleFileInformation


def _win_error_to_oserror(err: int, path: Path) -> OSError:
    """Map a Win32 error code from `GetLastError()` to the matching Python `OSError` subclass."""
    if err in {_WIN_ERROR_FILE_NOT_FOUND, _WIN_ERROR_PATH_NOT_FOUND}:
        return FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
    if err in {_WIN_ERROR_ACCESS_DENIED, _WIN_ERROR_SHARING_VIOLATION}:
        return PermissionError(errno.EACCES, f"Win32 error {err}", str(path))
    return OSError(None, f"Win32 error {err}", str(path), err)


def _win_read_regular_file(
    path: Path, max_bytes: int = _MAX_OWNER_BYTES
) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
    """
    Read a regular, non-reparse file `<= max_bytes` on Windows using `CreateFileW` with
    `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` and
    `FILE_FLAG_OPEN_REPARSE_POINT`, verifying `GetFileInformationByHandle` on the open
    handle. Falls back to `os.lstat` + `open("rb")` off Windows or without `ctypes`.
    """
    if sys.platform == "win32":
        ct = _import_ctypes()
        k32 = _win_kernel32()
        set_last_error = getattr(ct, "set_last_error", None) if ct is not None else None
        get_last_error = getattr(ct, "get_last_error", None) if ct is not None else None
        if (
            ct is not None
            and k32 is not None
            and set_last_error is not None
            and get_last_error is not None
        ):
            invalid_handle = ct.c_void_p(-1).value
            set_last_error(0)
            handle = k32.CreateFileW(
                str(path),
                _WIN_GENERIC_READ,
                _WIN_FILE_SHARE_ALL,
                None,
                _WIN_OPEN_EXISTING,
                _WIN_FILE_FLAG_OPEN_REPARSE_POINT | _WIN_FILE_FLAG_BACKUP_SEMANTICS,
                None,
            )
            if not handle or handle == invalid_handle:
                raise _win_error_to_oserror(int(get_last_error()), path)
            try:
                info = _win_by_handle_file_info_cls()()
                set_last_error(0)
                if not k32.GetFileInformationByHandle(handle, ct.byref(info)):
                    raise _win_error_to_oserror(int(get_last_error()), path)
                attrs = int(info.dwFileAttributes)
                if attrs & (_FILE_ATTRIBUTE_REPARSE_POINT | _WIN_FILE_ATTRIBUTE_DIRECTORY):
                    return "invalid", None
                size = (int(info.nFileSizeHigh) << 32) | int(info.nFileSizeLow)
                if size > max_bytes:
                    return "oversized", None
                raw = bytearray()
                while len(raw) <= max_bytes:
                    to_read = max_bytes + 1 - len(raw)
                    buf = ct.create_string_buffer(to_read)
                    nread = ct.c_uint32(0)
                    set_last_error(0)
                    if not k32.ReadFile(handle, buf, to_read, ct.byref(nread), None):
                        raise _win_error_to_oserror(int(get_last_error()), path)
                    if nread.value == 0:
                        break
                    raw.extend(buf.raw[: nread.value])
                if len(raw) > max_bytes:
                    return "oversized", None
                return "ok", bytes(raw)
            finally:
                k32.CloseHandle(handle)

    rst = os.lstat(path)
    if _is_symlink_or_reparse_point(rst) or not stat.S_ISREG(rst.st_mode):
        return "invalid", None
    if rst.st_size > max_bytes:
        return "oversized", None
    with path.open("rb") as fh:
        raw_bytes = fh.read(max_bytes + 1)
    if len(raw_bytes) > max_bytes:
        return "oversized", None
    return "ok", raw_bytes


def _read_regular_file(
    path: Path, max_bytes: int = _MAX_OWNER_BYTES
) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
    """
    Read a regular, non-symlink/non-reparse file `<= max_bytes` without blocking on FIFOs.

    Uses Win32 `CreateFileW` (`FILE_FLAG_OPEN_REPARSE_POINT`) + `GetFileInformationByHandle`
    on Windows, and `os.open(..., O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)` +
    `stat.S_ISREG(os.fstat(fd).st_mode)` on POSIX.
    """
    if sys.platform == "win32":
        return _win_read_regular_file(path, max_bytes)
    try:
        fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK)
    except FileNotFoundError:
        raise
    except OSError as exc:
        if exc.errno in _NOFOLLOW_OR_NONREG_ERRNOS:
            return "invalid", None
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return "invalid", None
        if st.st_size > max_bytes:
            return "oversized", None
        raw = bytearray()
        while len(raw) <= max_bytes and (chunk := os.read(fd, max_bytes + 1 - len(raw))):
            raw.extend(chunk)
        if len(raw) > max_bytes:
            return "oversized", None
        return "ok", bytes(raw)
    finally:
        os.close(fd)


def _unescape_mountinfo_path(raw: str) -> str:
    """Decode octal escapes (e.g. `\\040`) used in `/proc/self/mountinfo` mount points."""
    return _MOUNTINFO_OCTAL_RE.sub(lambda m: chr(int(m.group(1), 8)), raw)


def _linux_boot_id_is_authentic(boot_id_path: Path) -> bool:
    """
    Return `True` iff `boot_id_path` is a regular file on `/proc`'s filesystem and is not
    covered by a mount point in `/proc/self/mountinfo`.
    """
    try:
        st = os.lstat(boot_id_path)
        if not stat.S_ISREG(st.st_mode) or st.st_dev != os.stat(_LINUX_PROC_PATH).st_dev:
            return False
        mountinfo = _LINUX_MOUNTINFO_PATH.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return False
    target = boot_id_path.as_posix()
    for line in mountinfo.split("\n"):
        if not line:
            continue
        fields = line.split(" ", 5)
        if len(fields) < 5:
            continue
        mp = fields[4]
        if mp == target or _unescape_mountinfo_path(mp) == target:
            return False
    return True


@functools.lru_cache(maxsize=1)
def _local_boot_id() -> str | None:
    """Return an identifier for the current OS boot session, or `None` if unavailable."""
    if sys.platform.startswith("linux"):
        if not _linux_boot_id_is_authentic(_LINUX_BOOT_ID_PATH):
            return None
        with contextlib.suppress(OSError):
            return _LINUX_BOOT_ID_PATH.read_text(encoding="utf-8").strip() or None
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
    Return this machine's platform identifier with surrounding whitespace stripped,
    or `None` if unavailable: `/etc/machine-id` (else `/var/lib/dbus/machine-id`) on Linux,
    the hardware UUID (`gethostuuid()`) as an uppercase hyphenated UUID on macOS, and
    `MachineGuid` under `HKLM\\SOFTWARE\\Microsoft\\Cryptography` (64-bit view) on Windows.
    """
    if sys.platform.startswith("linux"):
        for raw_path in _LINUX_MACHINE_ID_PATHS:
            with contextlib.suppress(OSError):
                value = Path(raw_path).read_bytes().strip()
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
    """First 32 lowercase hex digits of HMAC-SHA256(platform_id, b'strif.mkdir_lock/v1.0 machine_id')."""
    digest = hmac.digest(platform_id, _MACHINE_ID_HMAC_MESSAGE, hashlib.sha256)
    return digest.hex()[:_MACHINE_ID_HEX_CHARS]


def _local_machine_id() -> str | None:
    """
    Return this machine's keyed `machine_id`, or `None` if unavailable.

    Read live rather than cached per process so daemons running across a VM snapshot
    restore immediately pick up a rotated `/etc/machine-id` / `MachineGuid`.
    """
    platform_id = _platform_machine_id()
    return _hash_machine_id(platform_id) if platform_id else None


def _is_exact_boot_id(value: str) -> bool:
    """
    Return `True` if `value` is a case-insensitive hyphenated RFC 4122 boot UUID on Linux
    or macOS. `boot:<seconds>` fallbacks, non-UUID strings, and Windows never qualify.
    """
    if sys.platform.startswith("linux") or sys.platform == "darwin":
        return _EXACT_BOOT_ID_RE.fullmatch(value) is not None
    return False


def _boot_ids_match(recorded: str | None, current: str | None) -> bool:
    """Compare two boot IDs: case-insensitive exact UUIDs, or `boot:<int>` within ±5s."""
    if recorded is None or current is None:
        return False
    if recorded == current:
        return True
    if _EXACT_BOOT_ID_RE.fullmatch(recorded) and _EXACT_BOOT_ID_RE.fullmatch(current):
        return recorded.lower() == current.lower()
    if recorded.startswith(_BOOT_PREFIX) and current.startswith(_BOOT_PREFIX):
        with contextlib.suppress(ValueError):
            delta = abs(int(recorded[len(_BOOT_PREFIX) :]) - int(current[len(_BOOT_PREFIX) :]))
            return delta <= _BOOT_FALLBACK_TOLERANCE_S
    return False


def _win_drive_root(path: Path) -> str | None:
    """Return `'<DRIVE>:\\'` for a local Windows drive path, rejecting UNC/network paths."""
    raw = os.fspath(path)
    upper = raw.upper()
    if upper.startswith(("\\\\?\\UNC\\", "\\\\.\\UNC\\", "//?/UNC/", "//./UNC/")):
        return None
    if raw.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")):
        raw = raw[4:]
    if raw.startswith(("\\\\", "//")):
        return None
    if len(raw) >= 2 and raw[0].isascii() and raw[0].isalpha() and raw[1] == ":":
        if len(raw) == 2 or raw[2] in {"\\", "/"}:
            return f"{raw[0].upper()}:\\"
    return None


def _linux_statfs_magic(path: Path) -> int | None:
    """Return Linux `struct statfs.f_type` magic for `path`, or `None` if unavailable."""
    if not sys.platform.startswith("linux"):
        return None
    ct = _import_ctypes()
    if ct is None:
        return None
    try:
        libc = ct.CDLL(None, use_errno=True)
        statfs_fn = (
            getattr(libc, "statfs64", None)
            if ct.sizeof(ct.c_void_p) == 4
            else getattr(libc, "statfs", None)
        ) or getattr(libc, "statfs", None)
        if statfs_fn is None:
            return None
        statfs_fn.argtypes = [ct.c_char_p, ct.c_void_p]
        statfs_fn.restype = ct.c_int
        # Far larger than the 120-byte Linux struct: a test that fakes `sys.platform` on macOS gets
        # the 2168-byte macOS struct here, which must not overflow the buffer.
        buf = ct.create_string_buffer(4096)
        if statfs_fn(os.fsencode(path), buf) != 0:
            return None
        # `struct statfs.f_type` is the first field (`__fsword_t`, word-sized) on all Linux ABIs.
        return int(ct.c_ulong.from_buffer(buf).value) & 0xFFFFFFFF
    except (OSError, AttributeError, TypeError, ValueError):
        return None


def _is_linux_smb_filesystem(path: Path) -> bool:
    """Return `True` iff `path`'s parent directory (or `path`) resides on a Linux CIFS/SMB mount."""
    if not sys.platform.startswith("linux"):
        return False
    # Check `path.parent` first: avoids a failing syscall when `path` is absent and never follows
    # a local symlink at `path` that points onto a remote SMB share.
    magic = _linux_statfs_magic(path.parent)
    if magic is None:
        magic = _linux_statfs_magic(path)
    return magic in _LINUX_SMB_FS_MAGICS


def _is_linux_smb_transient_error(exc: OSError, path: Path) -> bool:
    """Return `True` when `exc` is a Linux CIFS/SMB transient `EIO` share/delete collision."""
    return exc.errno == errno.EIO and _is_linux_smb_filesystem(path)


def _is_linux_smb_silly_rename(name: str, path: Path) -> bool:
    """Return `True` for Linux CIFS/SMB ephemeral `.__smb*` silly-rename placeholders."""
    return name.startswith(".__smb") and _is_linux_smb_filesystem(path)


def _read_proc_mountinfo() -> str | None:
    """Read `/proc/self/mountinfo` on Linux, returning `None` if unavailable."""
    try:
        # Decode bytes: text mode would turn a carriage return in a mount path into a newline.
        raw = Path("/proc/self/mountinfo").read_bytes()
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return None


def _linux_mount_id(path: Path) -> str | None:
    """Return the ID of the mount holding `path`, from `/proc/self/fdinfo`, or `None`."""
    try:
        fd = os.open(path, getattr(os, "O_PATH", os.O_RDONLY) | _O_CLOEXEC)
    except OSError:
        return None
    try:
        info = Path(f"/proc/self/fdinfo/{fd}").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    finally:
        os.close(fd)
    for line in info.split("\n"):
        key, _, value = line.partition(":")
        if key == "mnt_id":
            return value.strip()
    return None


def _linux_mount_fstype(path: Path) -> str | None:
    """
    Return the filesystem type of the mount holding `path`, or `None` if unresolved.

    Matches `/proc/self/mountinfo` by mount ID, not `st_dev`: btrfs reports a private `st_dev`
    for each subvolume, which mountinfo does not list.
    """
    if not sys.platform.startswith("linux"):
        return None
    mount_id = _linux_mount_id(path)
    raw = _read_proc_mountinfo()
    if mount_id is None or raw is None:
        return None
    for line in raw.split("\n"):
        # mount_id parent_id major:minor root mount_point options [opt...] - fstype source opts
        fields, _, source = line.partition(" - ")
        if fields.split(" ", 1)[0] == mount_id:
            return source.split(" ", 1)[0] or None
    return None


def _is_verified_local_filesystem(path: Path) -> bool:
    """
    Return `True` iff `path` is proven to reside on a local, non-shared filesystem.

    Used to gate earlier-boot reclaim (Rule 6.2): cloned VMs sharing a baked machine ID
    (e.g. `/etc/machine-id`) can only collide across boots on a shared/network mount.
    Fails closed (`False`) on any unrecognized filesystem type, passthrough mount
    (such as `9p` forwarding the host's `statfs` magic), or OS error.
    """
    ct = _import_ctypes()
    if ct is None:
        return False

    if sys.platform.startswith("linux"):
        fs_magic = _linux_statfs_magic(path)
        if fs_magic not in _LINUX_LOCAL_FS_MAGICS:
            return False
        return _linux_mount_fstype(path) in _LINUX_LOCAL_FSTYPES

    if sys.platform == "darwin":
        libc = _macos_libc()
        if libc is None:
            return False
        try:
            # Prefer 64-bit-inode statfs (`statfs$INODE64` on x86_64, `statfs64`/`statfs` on arm64).
            statfs_fn = (
                getattr(libc, "statfs$INODE64", None)
                or getattr(libc, "statfs64", None)
                or getattr(libc, "statfs", None)
            )
            if statfs_fn is None:
                return False
            statfs_fn.argtypes = [ct.c_char_p, ct.c_void_p]
            statfs_fn.restype = ct.c_int
            buf = ct.create_string_buffer(_MACOS_STATFS64_SIZE)
            if statfs_fn(os.fsencode(path), buf) != 0:
                return False
            f_flags = struct.unpack_from("@I", buf, _MACOS_STATFS64_FLAGS_OFFSET)[0]
            if not (f_flags & _MACOS_MNT_LOCAL):
                return False
            raw_fstype = buf.raw[
                _MACOS_STATFS64_FSTYPE_OFFSET : _MACOS_STATFS64_FSTYPE_OFFSET
                + _MACOS_STATFS64_FSTYPE_LEN
            ]
            fstype = raw_fstype.split(b"\x00", 1)[0].lower()
            return fstype in _MACOS_LOCAL_FS_TYPES
        except (OSError, AttributeError, ValueError, struct.error):
            return False

    if sys.platform == "win32":
        root = _win_drive_root(path)
        if root is None:
            return False
        k32 = _win_kernel32()
        if k32 is None or not hasattr(k32, "GetDriveTypeW"):
            return False
        try:
            return int(k32.GetDriveTypeW(root)) == _WIN_DRIVE_FIXED
        except (OSError, AttributeError, ValueError):
            return False

    return False


def _get_current_boot_time_utc() -> float | None:
    """Return this host's current boot time as UTC Unix seconds, or `None` if unavailable."""
    if sys.platform.startswith("linux"):
        btime = _linux_boot_time_s()
        return float(btime) if btime is not None else None

    if sys.platform == "darwin":
        ct = _import_ctypes()
        libc = _macos_libc()
        if ct is None or libc is None:
            return None
        tv_size = struct.calcsize("@li")
        buf_size = max(16, tv_size)
        tv = ct.create_string_buffer(buf_size)
        sz = ct.c_size_t(buf_size)
        if (
            libc.sysctlbyname(b"kern.boottime", tv, ct.byref(sz), None, 0) == 0
            and sz.value >= tv_size
        ):
            sec, usec = struct.unpack_from("@li", tv, 0)
            if sec > 0 and 0 <= usec < 1_000_000:
                return float(sec) + float(usec) / 1_000_000.0
        return None

    if sys.platform == "win32":
        k32 = _win_kernel32()
        if k32 is not None:
            with contextlib.suppress(OSError, AttributeError):
                return time.time() - float(k32.GetTickCount64()) / 1000.0

    return None


def _is_earlier_boot_of_this_machine(
    host: str,
    machine_id: str | None,
    pidns: str | None,
    recorded: str,
    current: str,
    *,
    lock_path: Path | None = None,
    token: str | None = None,
) -> bool:
    """
    Return `True` if a record matching this host, machine ID, and PID namespace (initial
    only on Linux) was written in an earlier boot of this machine (Rule 6.2).

    To stop cloned VMs with a baked machine ID (`/etc/machine-id`) from reclaiming each
    other's live locks on shared mounts, earlier-boot deadness additionally requires BOTH:
    1. `lock_path` resides on a verified local, non-shared filesystem, AND
    2. the lock token's embedded UTC acquisition timestamp strictly precedes this machine's
       current boot time by at least `_EARLIER_BOOT_MARGIN_S` (60 s).
    """
    if (
        not _is_text_field(host, allow_empty=False)
        or machine_id is None
        or host.lower() in _GENERIC_HOST_NAMES
    ):
        return False
    if sys.platform.startswith("linux") and pidns != _INITIAL_PIDNS:
        return False
    if not (_is_exact_boot_id(recorded) and _is_exact_boot_id(current)):
        return False
    if recorded.lower() == current.lower():
        return False
    if lock_path is None or not _is_verified_local_filesystem(lock_path):
        return False
    if token is None:
        return False
    token_utc = _parse_token_timestamp_utc(token)
    my_boot_time = _get_current_boot_time_utc()
    if token_utc is None or my_boot_time is None:
        return False
    return token_utc < (my_boot_time - _EARLIER_BOOT_MARGIN_S)


def _nstgid_names_only(status: str, pid: int) -> bool | None:
    """Return whether `NStgid:` in `/proc/self/status` lists exactly `[str(pid)]`, else `None`."""
    for line in status.split("\n"):
        if line.startswith("NStgid:"):
            return line.split()[1:] == [str(pid)]
    return None


def _procfs_is_own_pidns() -> bool:
    """Return `True` if `/proc` belongs to this process's own PID namespace."""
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


def _local_pidns(*, procfs_known_own: bool = False) -> str | None:
    """Return the current Linux PID namespace identifier when `/proc` is ours, else `None`."""
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            if not procfs_known_own and not _procfs_is_own_pidns():
                return None
            return os.readlink("/proc/self/ns/pid") or None
    return None


def _local_timens() -> str | None:
    """
    Return the current Linux time namespace identifier (`"time:[...]"`),
    `_TIMENS_UNSUPPORTED` (`""`) on kernels without time namespaces (`ENOENT`),
    or `None` on non-Linux platforms or when reading the namespace fails (`EACCES`, etc.).
    """
    if not sys.platform.startswith("linux"):
        return None
    for ns_path in ("/proc/thread-self/ns/time", "/proc/self/ns/time"):
        try:
            return os.readlink(ns_path) or None
        except FileNotFoundError:
            continue
        except OSError:
            return None
    return _TIMENS_UNSUPPORTED


def _linux_boot_time_s() -> int | None:
    """Read `btime` from `/proc/stat` without caching so NTP steps are reflected."""
    with contextlib.suppress(OSError, ValueError, IndexError):
        for line in Path("/proc/stat").read_text(encoding="utf-8", errors="replace").split("\n"):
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
        # State `Z` describes the thread-group leader only; `num_threads > 1` is still alive.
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
    pid: int, *, procfs_known_own: bool = False, need_create_time: bool = True
) -> tuple[bool, float | None, int | None] | None:
    """Query platform process state as `(alive, create_time_s, start_ticks)`, or `None`."""
    if sys.platform.startswith("linux"):
        if not procfs_known_own and not _cached_procfs_is_own_pidns():
            return None
        try:
            raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except (FileNotFoundError, ProcessLookupError):
            # Fall through to os.kill(pid, 0) for /proc hidepid=2 safety.
            return None
        except OSError:
            return None
        if not need_create_time:
            return _parse_linux_proc_stat(raw, clk_tck=0, boot_time_s=None)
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
        has_sync = True
        handle = k32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION | _WIN_SYNCHRONIZE, 0, pid)
        if not handle:
            err = int(get_last_error())
            if err == _WIN_ERROR_ACCESS_DENIED:
                has_sync = False
                set_last_error(0)
                handle = k32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
                if not handle:
                    err = int(get_last_error())
                    if err == _WIN_ERROR_ACCESS_DENIED:
                        return True, None, None
                    if err == _WIN_ERROR_INVALID_PARAMETER:
                        return False, None, None
                    return None
            elif err == _WIN_ERROR_INVALID_PARAMETER:
                return False, None, None
            else:
                return None
        try:
            # A signaled process handle proves exit even if the literal exit code is 259 (STILL_ACTIVE).
            if has_sync and int(k32.WaitForSingleObject(handle, 0)) == _WIN_WAIT_OBJECT_0:
                return False, None, None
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
    """Classify `pid` against recorded start times (Rules 6.3 and 6.4)."""
    if isinstance(pid, bool) or not isinstance(pid, int):
        return None
    max_pid = _MAX_WIN_PID if sys.platform == "win32" else _MAX_POSIX_PID
    if pid <= 0 or pid > max_pid:
        return None
    # On Linux, compare `start_ticks` directly without reading `/proc/stat` `btime`; only
    # compute `create_time` when `expected_start_ticks` is absent and `expected_create_time` is set.
    need_ct = not sys.platform.startswith("linux") or (
        expected_start_ticks is None and expected_create_time is not None
    )
    info = _platform_pid_info(pid, need_create_time=need_ct)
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
        if abs(expected_create_time - actual_ct) <= _CREATE_TIME_TOLERANCE_S:
            return "verified"
        if sys.platform.startswith("linux"):
            # On Linux `actual_ct = btime + start_ticks / CLK_TCK`, and `/proc/stat` `btime`
            # shifts with forward NTP/wall-clock steps. Without `start_ticks`, a `create_time`
            # mismatch can never prove a live Linux process dead; fail closed (`None` / unknown).
            return None
        if expected_create_time < actual_ct - _CREATE_TIME_TOLERANCE_S:
            return "dead"
        return None
    return "unverified"


def _probe_local_pid(
    pid: object,
    *,
    expected_create_time: float | None = None,
    expected_start_ticks: int | None = None,
) -> bool | None:
    """Return `True` if alive/not proven reused, `False` if strictly dead/reused, `None` if unknown."""
    identity = _pid_identity(
        pid, expected_create_time=expected_create_time, expected_start_ticks=expected_start_ticks
    )
    return None if identity is None else identity != "dead"


def _owner_pid_probe_args(owner: dict[str, object]) -> dict[str, Any]:
    """Return `_pid_identity()` / `_probe_local_pid()` keyword arguments for a validated owner."""
    raw_ticks = owner.get("start_ticks")
    raw_ct = owner.get("create_time")
    return {
        "expected_create_time": float(raw_ct) if isinstance(raw_ct, (int, float)) else None,
        "expected_start_ticks": (
            raw_ticks if isinstance(raw_ticks, int) and not isinstance(raw_ticks, bool) else None
        ),
    }


@dataclass(frozen=True)
class _LocalProcessIdentity:
    """
    Truly immutable per-process identity fields cached per `(_fork_generation, pid, platform)`.

    Mutable host fields (`host`, `machine_id`) are deliberately NOT cached here so
    processes running across a VM snapshot restore or hostname change pick up rotated
    identities immediately.
    """

    pid: int
    boot_id: str | None
    boot_id_field: str | None
    procfs_own: bool
    pidns: str | None
    pidns_field: str | None
    timens: str | None
    timens_field: str | None
    start_ticks: int | None
    create_time: float | None


_self_identity_cache: tuple[tuple[object, int, str], _LocalProcessIdentity] | None = None
_ORIG_PLATFORM_NODE = platform.node
_ORIG_OS_OPEN = os.open
_ORIG_OS_READLINK = os.readlink
_ORIG_PATH_READ_TEXT = Path.read_text
_ORIG_LOCAL_BOOT_ID = _local_boot_id
_ORIG_LOCAL_PIDNS = _local_pidns
_ORIG_LOCAL_TIMENS = _local_timens
_ORIG_PROCFS_IS_OWN_PIDNS = _procfs_is_own_pidns
_ORIG_PROCESS_IDENTITY_TIMES = _process_identity_times
_ORIG_PLATFORM_PID_INFO = _platform_pid_info


def _local_host() -> str:
    """
    Return this machine's current node name without Python's `platform._uname_cache`.

    `platform.node()` caches `uname()` for the lifetime of the process, so a process
    running before a VM snapshot or hostname change would keep the old hostname forever.
    Calling `os.uname().nodename` (POSIX) or `socket.gethostname()` (Windows) reads the
    live kernel hostname while honoring `platform.node` monkeypatches in tests.
    """
    if platform.node is not _ORIG_PLATFORM_NODE:
        return platform.node()
    uname_fn = getattr(os, "uname", None)
    if uname_fn is not None:
        return str(uname_fn().nodename)
    return socket.gethostname()


def _identity_hooks_unpatched() -> bool:
    """Return `True` when none of the cached identity-probing callables are monkeypatched."""
    return (
        os.open is _ORIG_OS_OPEN
        and os.readlink is _ORIG_OS_READLINK
        and Path.read_text is _ORIG_PATH_READ_TEXT
        and _local_boot_id is _ORIG_LOCAL_BOOT_ID
        and _local_pidns is _ORIG_LOCAL_PIDNS
        and _local_timens is _ORIG_LOCAL_TIMENS
        and _procfs_is_own_pidns is _ORIG_PROCFS_IS_OWN_PIDNS
        and _process_identity_times is _ORIG_PROCESS_IDENTITY_TIMES
        and _platform_pid_info is _ORIG_PLATFORM_PID_INFO
    )


def _compute_local_process_identity(pid: int) -> _LocalProcessIdentity:
    """Read this process's constant identity fields once for the current `(fork_gen, pid)`."""
    linux = sys.platform.startswith("linux")
    procfs_own = _procfs_is_own_pidns() if linux else True
    if linux and not procfs_own:
        create_time, start_ticks, pidns = None, None, None
    else:
        create_time, start_ticks = _process_identity_times(pid, procfs_known_own=True)
        pidns = _local_pidns(procfs_known_own=True)
    boot_id = _local_boot_id()
    timens = _local_timens()
    valid_ticks = start_ticks if start_ticks is not None and start_ticks >= 0 else None
    valid_ct = create_time if _is_valid_create_time(create_time) else None
    if linux and valid_ticks is None:
        # Never emit `create_time` alone on Linux; readers require `start_ticks` for reuse proof.
        valid_ct = None
    return _LocalProcessIdentity(
        pid=pid,
        boot_id=boot_id,
        boot_id_field=_optional_text_or_none(boot_id),
        procfs_own=procfs_own,
        pidns=pidns,
        pidns_field=_optional_text_or_none(pidns),
        timens=timens,
        timens_field=_optional_text_or_none(timens),
        start_ticks=valid_ticks,
        create_time=valid_ct,
    )


def _get_local_process_identity() -> _LocalProcessIdentity:
    """Return this process's cached constant identity, recomputing after fork or PID change."""
    global _self_identity_cache
    pid = os.getpid()
    key = (_fork_generation, pid, sys.platform)
    cached = _self_identity_cache
    if cached is not None and cached[0] == key:
        return cached[1]
    ident = _compute_local_process_identity(pid)
    _self_identity_cache = (key, ident)
    return ident


def _cached_procfs_is_own_pidns() -> bool:
    """Return cached `_procfs_is_own_pidns()` when unpatched, else probe directly."""
    if _identity_hooks_unpatched():
        return _get_local_process_identity().procfs_own
    return _procfs_is_own_pidns()


def _build_owner_identity() -> dict[str, object]:
    """
    Build the current process's `owner` object with all eight `mkdir_lock/v1.0` keys.

    Process-constant fields (`boot_id`, `pidns`, `timens`, `start_ticks`, `create_time`)
    are cached per `(_fork_generation, os.getpid())`, while `host` and `machine_id` are
    read live so processes running across a VM snapshot restore or hostname change pick up
    rotated identities immediately. If the OS returns an empty or text-invalid node name,
    `host` is recorded as `"(none)"`, and any invalid optional field becomes `None` so every
    written record passes validation.
    """
    ident = (
        _get_local_process_identity()
        if _identity_hooks_unpatched()
        else _compute_local_process_identity(os.getpid())
    )
    host = _local_host()
    machine_id = _local_machine_id()
    return {
        "host": host if _is_text_field(host, allow_empty=False) else _UNKNOWN_HOST_FALLBACK,
        "pid": ident.pid,
        "machine_id": _optional_text_or_none(machine_id),
        "boot_id": ident.boot_id_field,
        "pidns": ident.pidns_field,
        "timens": ident.timens_field,
        "start_ticks": ident.start_ticks,
        "create_time": ident.create_time,
    }


#
# ---- Strict Record Validation (`mkdir_lock/v1.x`) ----


def _is_int(raw: object) -> bool:
    return isinstance(raw, int) and not isinstance(raw, bool)


def _is_text_field(raw: object, *, allow_empty: bool) -> bool:
    """Bounded text: at most 255 code points with no forbidden control/surrogate/bidi chars."""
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
    """Process start time: finite number of Unix seconds `> 0` (bools excluded)."""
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
    Validate a `mkdir_lock/v1.x` `"owner"` object, returning a normalized copy or `None`.

    Required keys: `host` (non-empty text) and `pid` (`int` in `[1, 2**32 - 1]`).
    Optional nullable keys default to `None` when omitted (`machine_id`, `boot_id`,
    `pidns`, `timens`, `start_ticks`, `create_time`) and are strictly type/format-checked
    whenever present and non-null. Unknown extra keys are ignored for `v1.x` compatibility.
    """
    if not isinstance(raw_owner, dict):
        return None
    owner = {str(k): v for k, v in cast("dict[object, object]", raw_owner).items()}
    if not _REQUIRED_OWNER_KEYS <= owner.keys():
        return None
    pid = owner["pid"]
    if not _is_int(pid) or not 1 <= cast(int, pid) <= _MAX_WIN_PID:
        return None
    if not _is_text_field(owner["host"], allow_empty=False):
        return None
    for key in _OPTIONAL_OWNER_TEXT_KEYS:
        val = owner.get(key)
        if not _is_optional_text_field(val):
            return None
        owner.setdefault(key, None)
    create_time = owner.get("create_time")
    if create_time is not None and not _is_valid_create_time(create_time):
        return None
    owner.setdefault("create_time", None)
    start_ticks = owner.get("start_ticks")
    if start_ticks is not None and not (
        _is_int(start_ticks) and 0 <= cast(int, start_ticks) <= _MAX_START_TICKS
    ):
        return None
    owner.setdefault("start_ticks", None)
    return owner


def _probe_owner_liveness(
    owner: dict[str, object],
    *,
    lock_path: Path | None = None,
    token: str | None = None,
) -> bool | None:
    """
    Evaluate scoped local process liveness (Rule 6) for a validated `"owner"` object.

    Returns `True` (alive/unverified), `False` (strictly proven dead), or `None` (unknown /
    out of scope). Any missing, remote, generic, or mismatched scope fails closed (`None`).
    """
    cached_ident = _get_local_process_identity() if _identity_hooks_unpatched() else None
    local_host = _local_host()
    if not _is_text_field(local_host, allow_empty=False):
        return None
    host = owner.get("host")
    machine_id = _local_machine_id()
    if not (isinstance(host, str) and host == local_host and owner.get("machine_id") == machine_id):
        return None
    linux = sys.platform.startswith("linux")
    cur_pidns = cached_ident.pidns if cached_ident is not None else _local_pidns()
    raw_pidns = owner.get("pidns")
    rec_pidns = raw_pidns if isinstance(raw_pidns, str) else None
    if linux:
        if rec_pidns is None or cur_pidns is None or rec_pidns != cur_pidns:
            return None
    elif rec_pidns != cur_pidns:
        return None
    if sys.platform == "win32":
        # Windows has no exact boot ID; absolute creation times + known machine_id scope the probe.
        if machine_id is None:
            return None
    else:
        cur_boot = cached_ident.boot_id if cached_ident is not None else _local_boot_id()
        raw_boot = owner.get("boot_id")
        rec_boot = raw_boot if isinstance(raw_boot, str) else None
        if cur_boot is None or rec_boot is None:
            return None
        if not _boot_ids_match(rec_boot, cur_boot):
            earlier = _is_earlier_boot_of_this_machine(
                host,
                machine_id,
                cur_pidns,
                rec_boot,
                cur_boot,
                lock_path=lock_path,
                token=token,
            )
            return False if earlier else None
        if linux:
            local_timens = cached_ident.timens if cached_ident is not None else _local_timens()
            if local_timens is None:
                return None
            expected_timens = None if local_timens == _TIMENS_UNSUPPORTED else local_timens
            if owner.get("timens") != expected_timens:
                return None
    return _probe_local_pid(owner.get("pid"), **_owner_pid_probe_args(owner))


#
# ---- Public Types and Argument Validation ----


LockHolderState = Literal["running", "contended", "unknown", "dead", "invalid"]
"""Diagnostic state of the lock path reported on `LockTimeoutError.holder_state`."""


class LockTimeoutError(RuntimeError):
    """
    Raised when a lock cannot be acquired within the requested timeout.

    Inherits from `RuntimeError` rather than `OSError`/`TimeoutError` so internal
    `except OSError:` handlers around filesystem calls never swallow a lock timeout.

    Attributes:
        lock_path: The absolute lock path that could not be acquired.
        holder_token: The token of the valid lock record observed at timeout, or `None`
            if the lock path was absent, empty, unexpected, or unreadable due to an I/O error.
        holder_state: One of `"running"`, `"contended"`, `"unknown"`, `"dead"`, or
            `"invalid"`, so callers can choose between retrying and escalating without
            parsing the message. Inspection I/O errors (`EMFILE`, `EIO`, `EACCES`, etc.)
            report `"unknown"`, never `"invalid"`.
    """

    def __init__(
        self,
        message: str,
        *,
        lock_path: Path,
        holder_token: str | None = None,
        holder_state: LockHolderState = "unknown",
    ):
        super().__init__(message)
        self.lock_path: Path = lock_path
        self.holder_token: str | None = holder_token
        self.holder_state: LockHolderState = holder_state

    def __reduce__(self) -> tuple[object, ...]:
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
    no longer held by this acquisition at release time.

    The critical section may not have been exclusive. When the block itself raised,
    the loss is logged as a warning instead so the original exception propagates.

    Repeated wrong answers from a network filesystem can also cause this error. The lock may
    then still be held: `release_mkdir_lock(exc.lock_path, token=exc.token)` is safe to call
    either way.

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


class _ForeignEntriesLeftoverError(OSError):
    """Owner record was retired cleanly, but foreign entries prevented removing `<lock>`."""


@dataclass(frozen=True)
class MkdirLock:
    """
    Handle returned by `acquire_mkdir_lock()` for split acquire/release lock flows,
    bound to the acquisition's `token` and the acquiring process.

    Public attributes are `lock_path`, `token`, and `released`. A forked child neither
    holds nor releases its parent's lock, even when a PID-1 process forks into a nested
    PID namespace whose child also has PID 1. For deliberate cross-process operator
    recovery, call `release_mkdir_lock(lock_path, token=...)`.
    """

    lock_path: Path
    token: str
    _owner_pid: int = field(default_factory=os.getpid, repr=False, compare=False)
    _fork_generation: object = field(
        default_factory=lambda: _fork_generation, init=False, repr=False, compare=False
    )
    _lock: threading.RLock = field(
        default_factory=threading.RLock, init=False, repr=False, compare=False
    )
    _released: bool = field(default=False, init=False, repr=False, compare=False)
    _released_by_handle: bool = field(default=False, init=False, repr=False, compare=False)

    def _is_acquiring_process(self) -> bool:
        return os.getpid() == self._owner_pid and self._fork_generation is _fork_generation

    @property
    def released(self) -> bool:
        """`True` once this handle has released its acquisition."""
        return self._released_by_handle

    def release(self) -> bool:
        """
        Release this acquisition if `lock_path` still holds it.

        Inside `with mkdir_lock(...)`, an early or signal-handler `release()` ends the
        critical section cleanly and prevents a duplicate release or spurious
        `LockLostError` on `with`-block exit.

        Returns:
            `True` if this call released the lock; `False` if the lock was no longer
            held by this acquisition. Repeated wrong answers from a network filesystem can
            also cause `False`: the lock may then still be held, and calling `release()`
            again is safe. On Linux SMB, a record that another process left open can make a
            release take up to 60 s.

        Raises:
            RuntimeError: If called from a process other than the acquiring process
                (for example, a forked child).
            OSError: On filesystem errors; the lock may still be held and retrying
                `release()` is safe.
        """
        if not self._is_acquiring_process():
            raise RuntimeError(
                f"refusing to release lock {self.lock_path} from pid {os.getpid()}: it was "
                f"acquired by pid {self._owner_pid}, and a forked child never owns its parent's "
                f"lock (use release_mkdir_lock(lock_path, token=...) for a deliberate "
                f"cross-process release)"
            )
        with self._lock:
            if self._released:
                return False
            try:
                released = _release_checked(self.lock_path, token=self.token)
            except _ForeignEntriesLeftoverError:
                # Ownership was retired cleanly; only directory removal was blocked by foreign files.
                object.__setattr__(self, "_released_by_handle", True)
                object.__setattr__(self, "_released", True)
                raise
            if released:
                object.__setattr__(self, "_released_by_handle", True)
                object.__setattr__(self, "_released", True)
            return released

    def _release_for_context_exit(self) -> bool:
        """
        Context-manager exit release serialized per handle.

        Returns `True` if this handle (including an earlier or reentrant signal-handler
        `release()` call) released the lock, and `False` only if the lock was lost
        externally.
        """
        if not self._is_acquiring_process():
            return True
        with self._lock:
            if self._released:
                return self._released_by_handle
            try:
                released = _release_checked(self.lock_path, token=self.token)
            except _ForeignEntriesLeftoverError:
                object.__setattr__(self, "_released_by_handle", True)
                object.__setattr__(self, "_released", True)
                raise
            if released:
                object.__setattr__(self, "_released_by_handle", True)
                object.__setattr__(self, "_released", True)
            return released or self._released_by_handle


@dataclass(frozen=True)
class _LockInspection:
    kind: Literal["absent", "empty", "valid", "unread", "not_a_dir", "unexpected", "io_error"]
    dev: int = 0
    ino: int = 0
    mtime: float = 0.0
    info: dict[str, object] | None = None
    owner_file: str | None = None
    detail: str = ""
    uid: int = -1
    gid: int = -1

    @property
    def token(self) -> str | None:
        raw = self.info.get("token") if self.info is not None else None
        return raw if isinstance(raw, str) else None

    @property
    def owner(self) -> dict[str, object] | None:
        return _validate_owner(self.info.get("owner")) if self.info is not None else None


def _is_valid_lock_name(raw: object) -> bool:
    """
    Normative lock basename grammar shared across POSIX, macOS, and Windows:
    non-empty text (`<= 255` code points), not `.` or `..`, no `/` or `\\`, no trailing
    `.` or `' '` (ASCII space), no Windows DOS reserved device names (`CON`, `PRN`, `AUX`,
    `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, bare or followed by optional ASCII spaces before
    the first `.`), and not shaped like `.<name>.locktmp` under ASCII case folding plus
    U+212A.
    """
    if not _is_text_field(raw, allow_empty=False):
        return False
    assert isinstance(raw, str)
    if raw in {".", ".."} or "/" in raw or "\\" in raw:
        return False
    if raw.endswith((".", " ")):
        return False
    if _WINDOWS_RESERVED_NAME_RE.match(raw) is not None:
        return False
    return not (raw.startswith(".") and raw.translate(_LOCKTMP_CASE_FOLD).endswith(_LOCKTMP_SUFFIX))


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
            f"separator, bidirectional formatting, '/', or '\\' characters, no trailing '.' "
            f"or ' ', no Windows reserved device name, and must not match the reserved "
            f"'.<name>{_LOCKTMP_SUFFIX}' administration-directory pattern in any letter case)"
        )
    if not path.is_absolute():
        anchored = Path(os.getcwd()) / path
        path = anchored if anchored.is_absolute() else Path(os.path.abspath(raw))
    return path


def _validate_timing(timeout: float, poll_interval: float) -> None:
    if (
        isinstance(timeout, bool)
        or not math.isfinite(timeout)
        or timeout < 0
        or timeout > threading.TIMEOUT_MAX
    ):
        raise ValueError(
            f"timeout must be a finite non-negative number <= {threading.TIMEOUT_MAX}, "
            f"got {timeout!r}"
        )
    if (
        isinstance(poll_interval, bool)
        or not math.isfinite(poll_interval)
        or poll_interval < 0
        or poll_interval > threading.TIMEOUT_MAX
    ):
        raise ValueError(
            f"poll_interval must be a finite non-negative number <= {threading.TIMEOUT_MAX}, "
            f"got {poll_interval!r}"
        )


def _poll_jitter() -> float:
    """Return a uniform jitter multiplier in `[0.5, 1.5]` without mutating global `random` state."""
    return 0.5 + secrets.randbelow(1001) / 1000.0


#
# ---- Ephemeral `.<name>.locktmp/` and Directory Helpers ----


def _locktmp_dir(lock_path: Path) -> Path:
    return lock_path.parent / f".{lock_path.name}{_LOCKTMP_SUFFIX}"


def _is_symlink_or_reparse_point(st: os.stat_result) -> bool:
    """Return `True` for POSIX symlinks and Windows symlinks / NTFS junctions / reparse points."""
    return (
        stat.S_ISLNK(st.st_mode)
        or bool(getattr(st, "st_reparse_tag", 0))
        or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)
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
    if attempt < 4:
        return
    if attempt < 16:
        time.sleep(0.001)
    elif attempt < 32:
        time.sleep(0.01)
    else:
        time.sleep(0.1)


def _may_retry_locktmp(attempt: int, deadline: float | None) -> bool:
    """Allow the first few retries, which do not sleep, even when `deadline` has passed."""
    if attempt + 1 >= _LOCKTMP_RACE_RETRIES:
        return False
    return attempt < 4 or deadline is None or time.monotonic() < deadline


def _revalidate_parent_dir(parent: Path) -> None:
    """
    Make this client look at `parent` again on a network drive (best effort).

    Call this only after an operation contradicted what this client sees, for example when
    `mkdir(.locktmp)` fails with `EEXIST` but `lstat` says it is absent. A client can keep
    such a stale entry in two ways:

    - Default NFS caching trusts a directory for `acdirmin` (30 s by default). Listing it
      forces a check.
    - With NFSv4 directory delegations (Linux 7.0), a client trusts its cache for as long as
      the delegation lasts, and the server does not recall it when another mount on the same
      host makes the change. Listing or `fsync`ing the directory does not help, but setting
      its timestamp does. Lock operations already change the mtime of `parent`.
    """
    if _is_verified_local_filesystem(parent):
        return  # Always current, and listing a large directory is slow.
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            os.utime(parent)
    with contextlib.suppress(OSError):
        os.listdir(parent)


def _drop_stale_dir_cache(parent: Path, *children: Path) -> None:
    """
    Like `_revalidate_parent_dir()`, but also refresh the directories `children` in `parent`.

    A stale entry can rest on a delegation for the directory itself instead of its parent:
    `lstat(.locktmp)` then succeeds on the old directory, and using it fails with `ENOENT`.
    """
    if _is_verified_local_filesystem(parent):
        return
    if sys.platform.startswith("linux"):
        for path in children:
            _touch_dir_nofollow(path)
    _revalidate_parent_dir(parent)


def _lstat_dir_or_recheck_smb(path: Path) -> os.stat_result:
    """
    `os.lstat(path)` with bounded revalidation on Linux CIFS/SMB mounts.

    When a Samba backing filesystem (like ext4) immediately reuses an unlinked regular
    file's inode number for a new directory, Linux `cifs.ko` can briefly report `S_IFREG`
    or `ENOTDIR` before autodisabling `serverino`. Rechecking up to 3 times (~30 ms)
    clears that transient collision while failing immediately on symlinks, Windows reparse
    points, and non-SMB paths.
    """
    for attempt in range(4):
        try:
            st = os.lstat(path)
        except NotADirectoryError:
            if attempt < 3 and _is_linux_smb_filesystem(path):
                time.sleep(_WIN_RETRY_POLL_S)
                _revalidate_parent_dir(path.parent)
                continue
            raise
        if _is_symlink_or_reparse_point(st) or stat.S_ISDIR(st.st_mode):
            return st
        if attempt < 3 and _is_linux_smb_filesystem(path):
            time.sleep(_WIN_RETRY_POLL_S)
            _revalidate_parent_dir(path.parent)
            continue
        return st
    raise AssertionError("unreachable")  # pragma: no cover


def _require_real_dir(path: Path, message: str) -> None:
    """Verify `path` is a real directory (not a symlink/reparse point or regular file)."""
    st = _lstat_dir_or_recheck_smb(path)
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        raise NotADirectoryError(message)


def _ensure_locktmp_dir(lock_path: Path, *, deadline: float | None = None) -> Path:
    """Ensure `<parent>/.<name>.locktmp` exists as a real directory (refusing symlinks/non-dirs)."""
    locktmp = _locktmp_dir(lock_path)
    for attempt in range(_LOCKTMP_RACE_RETRIES):
        try:
            _retry_win_permission(functools.partial(os.mkdir, locktmp, _LOCK_DIR_MODE))
            return locktmp
        except FileExistsError:
            try:
                st = _retry_win_permission(functools.partial(_lstat_dir_or_recheck_smb, locktmp))
            except OSError as exc:
                if (
                    (_is_locktmp_race_error(exc) or _is_linux_smb_transient_error(exc, lock_path))
                    and _may_retry_locktmp(attempt, deadline)
                    and lock_path.parent.is_dir()
                ):
                    if exc.errno == errno.ESTALE:
                        # Force wire revalidation of a stuck stale NFSv4 positive dentry:
                        # `rmdir` cannot remove a non-empty dir or non-dir, and drops stale
                        # dcache entries immediately when the server reports ENOENT/empty.
                        with contextlib.suppress(OSError):
                            os.rmdir(locktmp)
                    _revalidate_parent_dir(lock_path.parent)
                    _locktmp_retry_backoff(attempt)
                    continue
                raise
            if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
                raise NotADirectoryError(
                    f"lock administration path is not a directory: {locktmp}"
                ) from None
            return locktmp
        except OSError as exc:
            if (
                _is_linux_smb_transient_error(exc, lock_path)
                and _may_retry_locktmp(attempt, deadline)
                and lock_path.parent.is_dir()
            ):
                _revalidate_parent_dir(lock_path.parent)
                _locktmp_retry_backoff(attempt)
                continue
            raise
    raise AssertionError("unreachable")  # pragma: no cover


def _replace_phantom_locktmp(lock_path: Path) -> bool:
    """
    On Linux SMB, replace a `.<name>.locktmp` that only this client still sees.

    If the client looks up a directory while another client deletes it, it can mark its entry
    "delete pending" and never ask the server about it again. `mkdir` then reports that the
    directory exists, and using it fails with `ENOENT`. Touching, listing, or removing it does
    not help, but renaming a new directory onto it does. A rename cannot replace a directory
    that has entries, so this is safe if `.<name>.locktmp` exists after all. Returns `True`
    if it replaced the directory.
    """
    if not _is_linux_smb_filesystem(lock_path):
        return False
    locktmp = _locktmp_dir(lock_path)
    try:
        if not stat.S_ISDIR(os.lstat(locktmp).st_mode):
            return False
        os.utime(locktmp, None, follow_symlinks=False)
        return False
    except FileNotFoundError:
        pass
    except OSError:
        return False
    # Without the lock name, so that a long one cannot make this name too long.
    fresh = locktmp.with_name(f".{_new_lock_token()}{_LOCKTMP_SUFFIX}")
    with contextlib.suppress(OSError):
        os.mkdir(fresh, _LOCK_DIR_MODE)
        try:
            os.rename(fresh, locktmp)
            return True
        except OSError:
            os.rmdir(fresh)
    return False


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


def _try_rmdir_empty_lock(path: Path, *, retry_win_deadline: float | None = None) -> bool:
    """Remove an unlocked empty lock directory after verifying it is not a symlink/reparse point."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        return False
    try:
        if sys.platform == "win32" and retry_win_deadline is not None:
            _retry_win_permission(functools.partial(os.rmdir, path), deadline=retry_win_deadline)
        else:
            os.rmdir(path)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _create_empty_exclusive_file(path: Path) -> None:
    with path.open("x", encoding="utf-8"):
        pass


def _probe_fs_now(lock_path: Path) -> float:
    """Measure filesystem clock by creating and removing an ephemeral `retire-<id>.json` probe."""
    probe: Path | None = None
    candidate = _locktmp_dir(lock_path) / f"retire-{_new_lock_token()}.json"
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
                    _drop_stale_dir_cache(lock_path.parent, _locktmp_dir(lock_path))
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
    global _release_locks_guard, _release_locks_pid
    pid = os.getpid()
    if _release_locks_pid != pid:
        # Guard against native C `fork()` calls that bypass Python's `register_at_fork`.
        _release_locks_guard = threading.RLock()
        _RELEASE_LOCKS.clear()
        _release_locks_pid = pid
    guard_lock = _release_locks_guard
    key = os.path.normcase(os.path.join(os.path.realpath(lock_path.parent), lock_path.name))
    with guard_lock:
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
        with guard_lock:
            entry = _RELEASE_LOCKS.get(key)
            if entry is not None and entry[0] is guard:
                if entry[1] <= 1:
                    del _RELEASE_LOCKS[key]
                else:
                    _RELEASE_LOCKS[key] = (guard, entry[1] - 1)


def _touch_dir_nofollow(path: Path) -> bool:
    try:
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
        if exc.errno in _NOFOLLOW_ERRNOS:
            return False
        try:
            st = os.lstat(path)
        except OSError:
            return False
        return stat.S_ISDIR(st.st_mode) and not _is_symlink_or_reparse_point(st)


def _touch_owner_file_best_effort(path: Path, owner_name: str) -> None:
    """Refresh `owner-<token>.json`'s timestamp best-effort before retirement."""
    with contextlib.suppress(OSError):
        if os.utime in os.supports_follow_symlinks:
            os.utime(path / owner_name, None, follow_symlinks=False)
        else:
            os.utime(path / owner_name, None)


def _find_single_owner_file_name(entries: list[str], expected_owner_file: str | None) -> str | None:
    if len(entries) != 1:
        return None
    name = entries[0]
    if expected_owner_file is not None:
        return name if name == expected_owner_file else None
    return name if _OWNER_FILE_RE.fullmatch(name) is not None else None


def _remove_flat_dir(detached: Path, *, owner_file: str | None = None) -> None:
    """Remove a staged/detached directory holding at most one regular `owner-<token>.json`."""
    expected_name = owner_file
    if expected_name is None and (m := _STAGE_ENTRY_RE.fullmatch(detached.name)) is not None:
        expected_name = _owner_filename(m.group(1))
    try:
        st = os.lstat(detached)
    except FileNotFoundError:
        return
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        raise NotADirectoryError(f"refusing to remove non-directory: {detached}")
    target_name = expected_name
    if target_name is None:
        with contextlib.suppress(FileNotFoundError):
            target_name = _find_single_owner_file_name(os.listdir(detached), None)
    if target_name is not None:
        file_path = detached / target_name
        with contextlib.suppress(FileNotFoundError):
            fst = os.lstat(file_path)
            if _is_symlink_or_reparse_point(fst) or not stat.S_ISREG(fst.st_mode):
                raise OSError(f"refusing to remove non-regular {target_name!r} in {detached}")
            _retry_win_permission(functools.partial(os.unlink, file_path))
    with contextlib.suppress(FileNotFoundError):
        _retry_win_permission(functools.partial(os.rmdir, detached))


#
# ---- Owner Record Parsing and Verification ----


def _reject_json_constant(token: str) -> object:
    """Reject non-standard JSON constants (`NaN`, `Infinity`, `-Infinity`) per RFC 8259."""
    raise ValueError(f"Non-standard JSON constant: {token!r}")


def _parse_owner_record_with_detail(
    raw: bytes,
    *,
    filename: str = "owner record",
    filename_token: str | None = None,
) -> tuple[dict[str, object] | None, str]:
    """
    Parse and validate a `mkdir_lock/v1.x` owner JSON record.

    `lock_name` is informational and optional on read (emitted by writers for human
    readability, never a reason to reject a record if missing or renamed).
    """
    try:
        decoded = cast(
            object, json.loads(raw.decode("utf-8"), parse_constant=_reject_json_constant)
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, f"invalid {filename}"
    if not isinstance(decoded, dict):
        return None, f"invalid {filename}"
    info = {str(k): v for k, v in cast("dict[object, object]", decoded).items()}
    raw_fmt = info.get("format")
    parsed_fmt = _parse_format_version(raw_fmt)
    if parsed_fmt is None:
        if isinstance(raw_fmt, str) and raw_fmt:
            shown = raw_fmt if len(raw_fmt) <= 64 else f"{raw_fmt[:61]}..."
            return None, f"{_UNSUPPORTED_FORMAT_DETAIL} {shown!r}"
        return None, f"missing or invalid lock format in {filename}"
    if parsed_fmt[0] != _LOCK_FORMAT_MAJOR:
        return None, f"{_UNSUPPORTED_FORMAT_DETAIL} {raw_fmt!r}"
    tok = info.get("token")
    if not _is_valid_token(tok):
        return None, f"invalid token in {filename}"
    if filename_token is not None and tok != filename_token:
        return None, f"token mismatch in {filename}"
    validated_owner = _validate_owner(info.get("owner"))
    if validated_owner is None:
        return None, f"invalid owner in {filename}"
    info["owner"] = validated_owner
    return info, ""


def _parse_owner_record(
    raw: bytes, *, filename_token: str | None = None
) -> dict[str, object] | None:
    info, _detail = _parse_owner_record_with_detail(raw, filename_token=filename_token)
    return info


#
# ---- Sidecar Pruning (Rule 5: `stage-<tok>/`, `retire-<id>.json`, `clean-<id>/`) ----


_SidecarVerdict = Literal["empty", "abandoned", "valid", "skip"]


def _verify_sidecar_dir(
    dir_path: Path,
    *,
    kind: Literal["stage", "clean"],
    suffix_token: str | None,
) -> tuple[_SidecarVerdict, str | None]:
    try:
        st = os.lstat(dir_path)
    except OSError:
        return "skip", None
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        return "skip", None
    try:
        entries = os.listdir(dir_path)
    except OSError:
        return "skip", None
    if not entries:
        return "empty", None
    if len(entries) != 1:
        return "skip", None
    entry = entries[0]
    m = _OWNER_FILE_RE.fullmatch(entry)
    if m is None:
        return "skip", None
    file_token = m.group(1)
    if kind == "stage" and (suffix_token is None or file_token != suffix_token):
        return "skip", None
    if kind == "clean" and suffix_token is not None and file_token != suffix_token:
        return "skip", None
    try:
        read_status, raw = _read_regular_file(dir_path / entry, _MAX_OWNER_BYTES)
        if read_status != "ok" or raw is None:
            return "skip", None
        live = os.lstat(dir_path)
    except OSError:
        return "skip", None
    if (
        _is_symlink_or_reparse_point(live)
        or not stat.S_ISDIR(live.st_mode)
        or (st.st_ino != 0 and (live.st_dev, live.st_ino) != (st.st_dev, st.st_ino))
    ):
        return "skip", None
    if len(raw) == 0:
        return "abandoned", entry
    if _parse_owner_record(raw, filename_token=file_token) is None:
        return "skip", None
    return "valid", entry


def _remove_verified_cleanup_dir(cleanup_path: Path, *, suffix_token: str | None) -> bool:
    verdict, owner_entry = _verify_sidecar_dir(
        cleanup_path, kind="clean", suffix_token=suffix_token
    )
    if verdict == "skip":
        return False
    if verdict in {"valid", "abandoned"} and owner_entry is not None:
        file_path = cleanup_path / owner_entry
        with contextlib.suppress(FileNotFoundError):
            fst = os.lstat(file_path)
            if _is_symlink_or_reparse_point(fst) or not stat.S_ISREG(fst.st_mode):
                return False
            _retry_win_permission(functools.partial(os.unlink, file_path))
    with contextlib.suppress(FileNotFoundError):
        _retry_win_permission(functools.partial(os.rmdir, cleanup_path))
    return True


def _prune_verified_sidecar_dir(
    locktmp: Path,
    entry_path: Path,
    *,
    kind: Literal["stage", "clean"],
    suffix_token: str | None,
    retention_s: float,
    now_s: float,
) -> bool:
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
    verdict, _owner_entry = _verify_sidecar_dir(entry_path, kind=kind, suffix_token=suffix_token)
    if verdict == "skip":
        return False
    if verdict == "empty":
        with contextlib.suppress(FileNotFoundError):
            _retry_win_permission(functools.partial(os.rmdir, entry_path))
            return True
        return False
    if kind == "clean":
        return _remove_verified_cleanup_dir(entry_path, suffix_token=None)
    # Detach expired `stage-<token>/` into `clean-<id>/` BEFORE unlinking `owner-<token>.json`
    # so a paused acquirer can never publish an emptied `stage-<token>/` into `<lock>`.
    cleanup_path = locktmp / f"clean-{_new_lock_token()}"
    try:
        _retry_win_permission(functools.partial(os.rename, entry_path, cleanup_path))
    except FileNotFoundError:
        return False
    _remove_verified_cleanup_dir(cleanup_path, suffix_token=suffix_token)
    return True


def _retire_receipt_age_s(st: os.stat_result, now_s: float) -> float:
    """Receipt age: `now_s - max(st_mtime, st_ctime)` on POSIX (`st_mtime` on Windows)."""
    ref = st.st_mtime if sys.platform == "win32" else max(st.st_mtime, st.st_ctime)
    return now_s - ref


def _prune_verified_retire_file(
    locktmp: Path,
    name: str,
    *,
    retention_s: float,
    now_s: float,
) -> bool:
    file_path = locktmp / name
    try:
        st = os.lstat(file_path)
    except OSError:
        return False
    if (
        _is_symlink_or_reparse_point(st)
        or not stat.S_ISREG(st.st_mode)
        or st.st_size > _MAX_OWNER_BYTES
        or _retire_receipt_age_s(st, now_s) <= retention_s
    ):
        return False
    try:
        read_status, raw = _read_regular_file(file_path, _MAX_OWNER_BYTES)
    except OSError:
        return False
    if read_status != "ok" or raw is None:
        return False
    if raw and _parse_owner_record(raw) is None:
        return False
    try:
        cur = os.lstat(file_path)
    except OSError:
        return False
    if (
        _is_symlink_or_reparse_point(cur)
        or not stat.S_ISREG(cur.st_mode)
        or (st.st_ino != 0 and (cur.st_dev, cur.st_ino) != (st.st_dev, st.st_ino))
        or _retire_receipt_age_s(cur, now_s) <= retention_s
    ):
        return False
    with contextlib.suppress(FileNotFoundError):
        _retry_win_permission(functools.partial(os.unlink, file_path))
        return True
    return False


def _prune_expired_sidecars(
    lock_path: Path,
    retention_s: float,
    *,
    now_s: float | None = None,
    exclude_names: frozenset[str] = _EMPTY_NAMES,
    max_entries: int | None = _MAX_PRUNE_CANDIDATES_PER_ACQUIRE,
) -> bool:
    """
    Prune `.<name>.locktmp/` protocol entries older than `retention_s` (Rule 5):
    `stage-<token>/` (detached via `clean-<id>/` first), `retire-<attempt_id>.json`
    (aged via `max(st_mtime, st_ctime)` on POSIX), and `clean-<id>/`. Non-matching names
    (including NFS `.nfs*`) are ignored and never touched. Never infers liveness.

    Streams `os.scandir()` without pre-statting the full directory and caps per-call work
    (`max_entries`, default 64 pruned entries) while advancing past unprunable entries so
    head-of-line leftovers cannot starve later expired sidecars.
    """
    locktmp = _locktmp_dir(lock_path)
    try:
        st_lt = os.lstat(locktmp)
    except FileNotFoundError:
        return False
    except OSError:
        log.debug("Could not stat %s for expired lock sidecars", locktmp)
        return False
    if _is_symlink_or_reparse_point(st_lt) or not stat.S_ISDIR(st_lt.st_mode):
        log.debug("Refusing to scan non-directory %s for expired lock sidecars", locktmp)
        return False

    pruned_any = False
    pruned_count = 0
    expired_attempts = 0
    scanned = 0
    max_expired_attempts = (
        None if max_entries is None else max_entries * _MAX_PRUNE_EXPIRED_ATTEMPT_MULTIPLIER
    )
    max_scanned = (
        None if max_entries is None else max(1024, max_entries * _MAX_PRUNE_SCAN_MULTIPLIER)
    )
    resolved_now: float | None = now_s

    try:
        with os.scandir(locktmp) as entries:
            for dir_entry in entries:
                if max_scanned is not None and scanned >= max_scanned:
                    break
                if max_entries is not None and pruned_count >= max_entries:
                    break
                if max_expired_attempts is not None and expired_attempts >= max_expired_attempts:
                    break
                scanned += 1
                name = dir_entry.name
                if name in exclude_names:
                    continue
                m_stage = _STAGE_ENTRY_RE.fullmatch(name)
                m_retire = None if m_stage else _RETIRE_ENTRY_RE.fullmatch(name)
                m_clean = None if (m_stage or m_retire) else _CLEAN_ENTRY_RE.fullmatch(name)
                if not (m_stage or m_retire or m_clean):
                    continue
                entry_path = locktmp / name
                try:
                    est = os.lstat(entry_path)
                except OSError:
                    continue
                if _is_symlink_or_reparse_point(est):
                    continue
                if stat.S_ISDIR(est.st_mode) and (m_stage is not None or m_clean is not None):
                    if resolved_now is None:
                        resolved_now = _probe_fs_now(lock_path)
                    if (resolved_now - est.st_mtime) <= retention_s:
                        continue
                    expired_attempts += 1
                    kind: Literal["stage", "clean"] = "stage" if m_stage is not None else "clean"
                    suffix_tok = m_stage.group(1) if m_stage is not None else None
                    with contextlib.suppress(OSError):
                        if _prune_verified_sidecar_dir(
                            locktmp,
                            entry_path,
                            kind=kind,
                            suffix_token=suffix_tok,
                            retention_s=retention_s,
                            now_s=resolved_now,
                        ):
                            pruned_any = True
                            pruned_count += 1
                elif m_retire is not None and stat.S_ISREG(est.st_mode):
                    if resolved_now is None:
                        resolved_now = _probe_fs_now(lock_path)
                    if _retire_receipt_age_s(est, resolved_now) <= retention_s:
                        continue
                    expired_attempts += 1
                    with contextlib.suppress(OSError):
                        if _prune_verified_retire_file(
                            locktmp,
                            name,
                            retention_s=retention_s,
                            now_s=resolved_now,
                        ):
                            pruned_any = True
                            pruned_count += 1
    except FileNotFoundError:
        return pruned_any
    except OSError:
        log.debug("Could not scan %s for expired lock sidecars", locktmp)
        return pruned_any

    _try_remove_empty_locktmp(lock_path)
    return pruned_any


def _maybe_prune_expired_sidecars(state: _AcquireState) -> bool:
    """
    Throttle post-commit sidecar pruning to at most once per `retention_s / 4` per
    `(lock_path, fork_generation, pid)`, and skip pruning on `timeout == 0` try-locks.
    """
    global _last_prune_guard, _last_prune_pid
    if state.timeout == 0:
        return False
    pid = os.getpid()
    if _last_prune_pid != pid:
        # Guard against native C `fork()` bypassing `os.register_at_fork`.
        _last_prune_guard = threading.RLock()
        _LAST_PRUNE_MONO.clear()
        _last_prune_pid = pid
    guard = _last_prune_guard
    interval = state.retention_s / 4.0
    key = (os.path.normcase(os.fspath(state.path)), _fork_generation, pid)
    now_mono = time.monotonic()
    with guard:
        last = _LAST_PRUNE_MONO.get(key)
        if last is not None and (now_mono - last) < interval:
            return False
        if len(_LAST_PRUNE_MONO) >= _MAX_LAST_PRUNE_ENTRIES:
            _LAST_PRUNE_MONO.clear()
        _LAST_PRUNE_MONO[key] = now_mono

    now_s: float | None = None
    with contextlib.suppress(OSError):
        now_s = os.lstat(state.path).st_mtime
    try:
        return _prune_expired_sidecars(state.path, state.retention_s, now_s=now_s)
    except BaseException:
        with guard:
            if _LAST_PRUNE_MONO.get(key) == now_mono:
                _LAST_PRUNE_MONO.pop(key, None)
        raise


#
# ---- Staging & Optional Durability (Rule 3.2) ----


_FSYNC_UNSUPPORTED_ERRNOS = frozenset(
    {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, getattr(errno, "ENOSYS", errno.EINVAL)}
)
_DIR_OPEN_UNSUPPORTED_ERRNOS = _FSYNC_UNSUPPORTED_ERRNOS | frozenset({errno.EISDIR})
_WIN_FLUSH_UNSUPPORTED_ERRORS = frozenset({_WIN_ERROR_INVALID_FUNCTION, _WIN_ERROR_NOT_SUPPORTED})


def _win_flush_file_buffers(fd: int) -> bool:
    """Flush `fd` via Win32 `FlushFileBuffers` so real Win32 errors are not masked as `EBADF`."""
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
    """Flush a descriptor to storage, suppressing only unsupported-op errnos."""
    if sys.platform == "win32" and _win_flush_file_buffers(fd):
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in _FSYNC_UNSUPPORTED_ERRNOS:
            raise


def _fsync_dir_if_supported(path: Path, *, map_missing_to_vanished: bool = False) -> None:
    """
    Make a directory's entries durable where supported (not Windows).

    Suppresses only `_DIR_OPEN_UNSUPPORTED_ERRNOS` on `os.open` (and `_FSYNC_UNSUPPORTED_ERRNOS`
    on `os.fsync`), propagating real errors such as `EIO`, `ESTALE`, `EACCES`, `ELOOP`, and
    `EMFILE`. When `map_missing_to_vanished=True`, `FileNotFoundError` from `os.open` raises
    `_StageVanishedError` while `FileNotFoundError` from `os.fsync` still propagates.
    """
    if not _O_DIRECTORY:
        return
    try:
        dir_fd = os.open(path, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)
    except FileNotFoundError as exc:
        if map_missing_to_vanished:
            raise _StageVanishedError(exc) from exc
        raise
    except OSError as exc:
        if exc.errno in _DIR_OPEN_UNSUPPORTED_ERRNOS:
            return
        raise
    try:
        _fsync_if_supported(dir_fd)
    finally:
        os.close(dir_fd)


class _StageVanishedError(Exception):
    """
    Raised by `_prepare_stage_dir()` when a stage directory vanished or hit a retransmitted
    `MKDIR` (`EEXIST`). Flush or `close()` failures never raise `_StageVanishedError`.
    """

    def __init__(self, error: OSError) -> None:
        super().__init__(str(error))
        self.error: OSError = error


def _prepare_stage_dir(
    lock_path: Path, token: str, *, fsync: bool = True, deadline: float | None = None
) -> tuple[Path, os.stat_result]:
    encoded = json.dumps(
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": lock_path.name,
            "token": token,
            "owner": _build_owner_identity(),
        },
        sort_keys=True,
    ).encode("utf-8")
    owner_name = _owner_filename(token)
    candidate = _locktmp_dir(lock_path) / f"stage-{token}"
    mkdir_op = functools.partial(os.mkdir, candidate, _LOCK_DIR_MODE)
    stage_dir: Path | None = None
    fd = -1
    replaced_phantom = False
    try:
        for attempt in range(_LOCKTMP_RACE_RETRIES):
            try:
                _ensure_locktmp_dir(lock_path, deadline=deadline)
            except OSError as exc:
                if _is_locktmp_race_error(exc) and lock_path.parent.is_dir():
                    # Do not nest 64x64 retries here; let `acquire_mkdir_lock` check deadline.
                    raise _StageVanishedError(exc) from exc
                raise
            try:
                _retry_win_permission(mkdir_op)
                stage_dir = candidate
                break
            except FileExistsError as exc:
                # Retransmitted NFS MKDIR whose first reply was lost; clean empty dir & restage.
                with contextlib.suppress(OSError):
                    os.rmdir(candidate)
                raise _StageVanishedError(exc) from exc
            except OSError as exc:
                if (
                    (_is_locktmp_race_error(exc) or _is_linux_smb_transient_error(exc, lock_path))
                    and _may_retry_locktmp(attempt, deadline)
                    and lock_path.parent.is_dir()
                ):
                    _drop_stale_dir_cache(lock_path.parent, _locktmp_dir(lock_path))
                    if attempt >= _SMB_PHANTOM_AFTER_RETRIES:
                        _replace_phantom_locktmp(lock_path)
                    _locktmp_retry_backoff(attempt)
                    continue
                if isinstance(exc, FileNotFoundError) or exc.errno == errno.ESTALE:
                    # A short timeout can end before the check above, so check here too.
                    if (
                        not replaced_phantom
                        and attempt + 1 < _LOCKTMP_RACE_RETRIES
                        and _replace_phantom_locktmp(lock_path)
                    ):
                        replaced_phantom = True
                        continue
                    raise _StageVanishedError(exc) from exc
                raise
        assert stage_dir is not None
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC | _O_BINARY
        try:
            # Mode 0o664 (umask-masked) allows shared-group reclaimers under umask 002 to utime.
            fd = os.open(stage_dir / owner_name, flags, 0o664)
        except (FileNotFoundError, FileExistsError) as exc:
            raise _StageVanishedError(exc) from exc
        written = 0
        while written < len(encoded):
            n = os.write(fd, encoded[written:])
            if n <= 0:
                raise OSError("short write while staging lock owner record")
            written += n
        if fsync:
            _fsync_if_supported(fd)
        # Detach fd before os.close() so NFS close-time flush errors are never double-closed.
        fd_to_close = fd
        fd = -1
        os.close(fd_to_close)
        if fsync:
            _fsync_dir_if_supported(stage_dir, map_missing_to_vanished=True)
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
                _remove_flat_dir(stage_dir, owner_file=owner_name)
        _try_remove_empty_locktmp(lock_path)
        raise


#
# ---- Lock Path Inspection (Rule 2) ----


# Records read on Linux SMB mounts, by lock path and token. A record never changes, and no
# token is used twice, so listing `<lock>` is enough to see that the holder is still the same.
_smb_records: dict[tuple[str, str], bytes] = {}


def _remember_smb_record(lock_path: Path, token: str, raw: bytes) -> None:
    if (str(lock_path), token) not in _smb_records and _is_linux_smb_filesystem(lock_path):
        if len(_smb_records) >= _SMB_MAX_REMEMBERED_RECORDS:
            _smb_records.clear()
        _smb_records[str(lock_path), token] = raw


def _inspect_lock_path(
    lock_path: Path,
    *,
    raise_on_error: bool = False,
    target_token: str | None = None,
    defer_read: Callable[[str], bool] | None = None,
) -> _LockInspection:
    """
    Inspect `lock_path` into `"absent"`, `"not_a_dir"`, `"empty"`, `"valid"`, `"unexpected"`,
    or `"io_error"`. Returns `"unread"` for a held lock if its record was not read before and
    `defer_read(token)` returns `True`.

    Unified path-based implementation across POSIX, macOS, and Windows: refuses symlinks
    and reparse points via `os.lstat`, reads `owner-<token>.json` through `_read_regular_file`
    (`O_NOFOLLOW | O_NONBLOCK` on POSIX, `CreateFileW` with `FILE_FLAG_OPEN_REPARSE_POINT` on
    Windows), and retries bounded in-flight transitions and Windows `STATUS_DELETE_PENDING`.
    Operational `OSError`s (`EMFILE`, `EIO`, `EACCES`, `ETIMEDOUT`, etc.) produce `"io_error"`
    so callers report `holder_state="unknown"` rather than advising deletion of a healthy lock.
    """
    st: os.stat_result | None = None
    for dp_attempt in range(_WIN_DELETE_PENDING_RETRIES):
        try:
            st = _lstat_dir_or_recheck_smb(lock_path)
            break
        except FileNotFoundError:
            return _LockInspection(kind="absent")
        except NotADirectoryError:
            return _LockInspection(kind="not_a_dir", detail="lock path is not a directory")
        except PermissionError as exc:
            if sys.platform == "win32" and dp_attempt + 1 < _WIN_DELETE_PENDING_RETRIES:
                time.sleep(_WIN_RETRY_POLL_S)
                continue
            if raise_on_error:
                raise
            return _LockInspection(kind="io_error", detail=str(exc))
        except OSError as exc:
            if exc.errno in _NOFOLLOW_ERRNOS:
                return _LockInspection(kind="not_a_dir", detail="lock path is a symlink")
            if raise_on_error:
                raise
            if exc.errno == errno.ESTALE:
                return _LockInspection(kind="absent")
            return _LockInspection(kind="io_error", detail=str(exc))
    assert st is not None
    dir_st: os.stat_result = st

    if _is_symlink_or_reparse_point(dir_st):
        return _LockInspection(kind="not_a_dir", detail="lock path is a symlink or reparse point")
    if not stat.S_ISDIR(dir_st.st_mode):
        return _LockInspection(kind="not_a_dir", detail="lock path is not a directory")

    def _lstat_live_dir() -> os.stat_result | None:
        try:
            live = _lstat_dir_or_recheck_smb(lock_path)
        except FileNotFoundError:
            return None
        except NotADirectoryError:
            return None
        except OSError:
            if raise_on_error:
                raise
            return None
        if _is_symlink_or_reparse_point(live) or not stat.S_ISDIR(live.st_mode):
            return None
        return live

    def _still_same_dir() -> bool:
        live = _lstat_live_dir()
        if live is None:
            return False
        return dir_st.st_ino == 0 or (live.st_dev, live.st_ino) == (dir_st.st_dev, dir_st.st_ino)

    def _bad(detail: str) -> _LockInspection:
        return _LockInspection(
            "unexpected",
            dir_st.st_dev,
            dir_st.st_ino,
            dir_st.st_mtime,
            detail=detail,
            uid=dir_st.st_uid,
            gid=dir_st.st_gid,
        )

    def _io_err(detail: str) -> _LockInspection:
        return _LockInspection(
            "io_error",
            dir_st.st_dev,
            dir_st.st_ino,
            dir_st.st_mtime,
            detail=detail,
            uid=dir_st.st_uid,
            gid=dir_st.st_gid,
        )

    last_detail = ""
    for attempt in range(_INSPECT_TRANSITION_RETRIES):
        entries: list[str] | None = None
        for dp_attempt in range(_WIN_DELETE_PENDING_RETRIES):
            try:
                entries = os.listdir(lock_path)
                break
            except FileNotFoundError:
                return _LockInspection(kind="absent")
            except PermissionError as exc:
                if sys.platform == "win32" and dp_attempt + 1 < _WIN_DELETE_PENDING_RETRIES:
                    time.sleep(_WIN_RETRY_POLL_S)
                    if not _still_same_dir():
                        return _LockInspection(kind="absent")
                    continue
                if not _still_same_dir():
                    return _LockInspection(kind="absent")
                if raise_on_error:
                    raise
                return _io_err(str(exc))
            except OSError as exc:
                if not _still_same_dir():
                    return _LockInspection(kind="absent")
                if raise_on_error:
                    raise
                if exc.errno == errno.ESTALE:
                    return _LockInspection(kind="absent")
                return _io_err(str(exc))
        assert entries is not None

        live_dir = _lstat_live_dir()
        if live_dir is None:
            return _LockInspection(kind="absent")
        dir_st = live_dir
        visible_entries = [
            name for name in entries if not _is_linux_smb_silly_rename(name, lock_path)
        ]
        if not visible_entries:
            return _LockInspection(
                "empty",
                dir_st.st_dev,
                dir_st.st_ino,
                dir_st.st_mtime,
                uid=dir_st.st_uid,
                gid=dir_st.st_gid,
            )
        if len(visible_entries) > 1:
            if target_token is not None:
                target_name = _owner_filename(target_token)
                if target_name in visible_entries:
                    entry = target_name
                else:
                    if any(_OWNER_FILE_RE.fullmatch(n) for n in visible_entries):
                        return _LockInspection(kind="absent")
                    return _bad(f"lock directory contains {len(visible_entries)} entries")
            else:
                return _bad(f"lock directory contains {len(visible_entries)} entries")
        else:
            entry = visible_entries[0]

        m = _OWNER_FILE_RE.fullmatch(entry)
        if m is None:
            return _bad(f"unexpected entry {entry!r} in lock directory")
        filename_token = m.group(1)
        if target_token is not None and filename_token != target_token:
            # Another holder's lock. Its record does not matter, and opening it on SMB can
            # disturb that holder's release.
            return _LockInspection(kind="absent")
        rec_path = lock_path / entry

        raw: bytes | None = None
        read_error: OSError | None = None
        bad_result: _LockInspection | None = None
        remembered = _smb_records.get((str(lock_path), filename_token))
        if remembered is not None:
            raw = remembered
        elif defer_read is not None and defer_read(filename_token):
            return _LockInspection(
                "unread",
                dir_st.st_dev,
                dir_st.st_ino,
                dir_st.st_mtime,
                owner_file=entry,
                detail="record not read yet",
                uid=dir_st.st_uid,
                gid=dir_st.st_gid,
            )
        for dp_attempt in range(_WIN_DELETE_PENDING_RETRIES):
            if raw is not None:
                break
            try:
                read_status, read_bytes = _read_regular_file(rec_path, _MAX_OWNER_BYTES)
                if read_status == "invalid":
                    if not _still_same_dir():
                        return _LockInspection(kind="absent")
                    bad_result = _bad(f"invalid {entry}")
                    break
                if read_status == "oversized":
                    if not _still_same_dir():
                        return _LockInspection(kind="absent")
                    bad_result = _bad(f"{entry} exceeds max size")
                    break
                raw = read_bytes
                break
            except PermissionError as exc:
                if sys.platform == "win32" and dp_attempt + 1 < _WIN_DELETE_PENDING_RETRIES:
                    time.sleep(_WIN_RETRY_POLL_S)
                    if not _still_same_dir():
                        return _LockInspection(kind="absent")
                    continue
                read_error = exc
                break
            except OSError as exc:
                read_error = exc
                break

        if bad_result is not None:
            return bad_result
        if isinstance(read_error, FileNotFoundError):
            if not _still_same_dir():
                return _LockInspection(kind="absent")
            last_detail = str(read_error)
            if attempt + 1 < _INSPECT_TRANSITION_RETRIES:
                continue
            if _try_rmdir_empty_lock(lock_path) or not _still_same_dir():
                return _LockInspection(kind="absent")
            return _io_err(f"missing {entry}")
        if read_error is not None:
            if not _still_same_dir():
                return _LockInspection(kind="absent")
            if read_error.errno == errno.ESTALE:
                last_detail = str(read_error)
                if raise_on_error:
                    still_listed = False
                    with contextlib.suppress(OSError):
                        still_listed = entry in os.listdir(lock_path)
                    if still_listed:
                        if _try_rmdir_empty_lock(lock_path) or not _still_same_dir():
                            return _LockInspection(kind="absent")
                        raise read_error
                if attempt + 1 < _INSPECT_TRANSITION_RETRIES:
                    continue
                if _try_rmdir_empty_lock(lock_path) or not _still_same_dir():
                    return _LockInspection(kind="absent")
                if raise_on_error:
                    raise read_error
                return _io_err(last_detail)
            if read_error.errno in _NOFOLLOW_OR_NONREG_ERRNOS:
                return _bad(f"invalid {entry}")
            if raise_on_error:
                raise read_error
            return _io_err(str(read_error))

        assert raw is not None
        if len(raw) > _MAX_OWNER_BYTES:
            if not _still_same_dir():
                return _LockInspection(kind="absent")
            return _bad(f"{entry} exceeds max size")
        info, parse_detail = _parse_owner_record_with_detail(
            raw, filename=entry, filename_token=filename_token
        )
        live_after = _lstat_live_dir()
        if live_after is None:
            return _LockInspection(kind="absent")
        if info is None:
            if (
                dir_st.st_ino != 0
                and (live_after.st_dev, live_after.st_ino) != (dir_st.st_dev, dir_st.st_ino)
                and attempt + 1 < _INSPECT_TRANSITION_RETRIES
            ):
                dir_st = live_after
                continue
            return _bad(parse_detail)
        dir_st = live_after
        if defer_read is not None or target_token is not None:
            _remember_smb_record(lock_path, filename_token, raw)
        return _LockInspection(
            "valid",
            dir_st.st_dev,
            dir_st.st_ino,
            dir_st.st_mtime,
            info=info,
            owner_file=entry,
            uid=dir_st.st_uid,
            gid=dir_st.st_gid,
        )
    return _io_err(last_detail or "lock directory changed repeatedly during inspection")


#
# ---- Cross-User Helpers & Timeout Diagnostics ----


def _with_cross_user_hint(exc: OSError, action: str) -> PermissionError:
    return PermissionError(
        exc.errno, f"{exc.strerror or exc} ({action}; {_CROSS_USER_HINT})", exc.filename
    )


def _is_transient_denial(exc: OSError) -> bool:
    return isinstance(exc, PermissionError) or exc.errno == errno.EBUSY


def _is_other_users_lock(insp: _LockInspection, own_uid: int | None) -> bool:
    return own_uid is not None and insp.uid >= 0 and insp.uid != own_uid


def _locktmp_shuts_out_holder(lock_path: Path, insp: _LockInspection) -> bool:
    """
    Return `True` if another user's holder could not write into `.<name>.locktmp/`.

    Allows root (`uid == 0`), same UID, matching group with `wx`, other `wx`, and
    POSIX/NFSv4 ACL xattrs reported by `os.listxattr(locktmp, follow_symlinks=False)`.
    """
    if insp.uid == 0:
        return False
    locktmp = _locktmp_dir(lock_path)
    try:
        st = os.lstat(locktmp)
    except OSError:
        return False
    if st.st_uid == insp.uid:
        return False
    group_wx = stat.S_IWGRP | stat.S_IXGRP
    if st.st_mode & group_wx == group_wx and insp.gid >= 0 and st.st_gid == insp.gid:
        return False
    other_wx = stat.S_IWOTH | stat.S_IXOTH
    if st.st_mode & other_wx == other_wx:
        return False
    listxattr = getattr(os, "listxattr", None)
    if listxattr is not None:
        with contextlib.suppress(OSError):
            xattrs = listxattr(locktmp, follow_symlinks=False)
            if any(attr in _ACL_XATTR_NAMES for attr in xattrs):
                return False
    return True


def _parent_is_sticky(lock_path: Path) -> bool:
    """Return `True` if `lock_path.parent` has the POSIX sticky bit (`S_ISVTX`) set."""
    try:
        return bool(os.stat(lock_path.parent).st_mode & stat.S_ISVTX)
    except OSError:
        return False


def _linux_overflow_uid() -> int | None:
    """Return Linux `/proc/sys/kernel/overflowuid`, or `None` off Linux or if unreadable."""
    if not sys.platform.startswith("linux"):
        return None
    with contextlib.suppress(OSError, ValueError):
        return int(Path("/proc/sys/kernel/overflowuid").read_text(encoding="ascii").strip())
    return None


_TimeoutVerdict = Literal[
    "self", "running", "unverified", "unknown", "dead", "contended", "invalid", "io_error"
]
_HOLDER_STATES: dict[_TimeoutVerdict, LockHolderState] = {
    "self": "running",
    "running": "running",
    "unverified": "unknown",
    "unknown": "unknown",
    "dead": "dead",
    "contended": "contended",
    "invalid": "invalid",
    "io_error": "unknown",
}


def _judge_holder_at_timeout(insp: _LockInspection, lock_path: Path) -> _TimeoutVerdict:
    if insp.kind == "io_error":
        return "io_error"
    if insp.kind in {"unexpected", "not_a_dir"}:
        return "invalid"
    if insp.kind != "valid" or insp.token is None:
        return "contended"
    owner = insp.owner
    if owner is None:
        return "unknown"
    liveness = _probe_owner_liveness(owner, lock_path=lock_path, token=insp.token)
    if liveness is None:
        return "unknown"
    if liveness is False:
        return "dead"
    pid = owner.get("pid")
    identity = _pid_identity(pid, **_owner_pid_probe_args(owner))
    if identity == "verified":
        return "self" if pid == os.getpid() else "running"
    if identity == "dead":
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
    stage_error: OSError | None = None,
) -> str:
    if verdict == "io_error":
        detail = f"could not inspect lock path: {insp.detail or 'I/O error'}"
        action = (
            "the holder state is unknown because reading the lock path failed (do not delete "
            "the lock without verifying no process holds it): check filesystem health, "
            "permissions, or open-file limits, then retry"
        )
    elif verdict == "invalid":
        detail = insp.detail or "unexpected lock path state"
        if detail.startswith(_UNSUPPORTED_FORMAT_DETAIL):
            action = (
                "a newer version of strif may hold this lock: do not remove it; use the same "
                "version in every process that shares the lock"
            )
        else:
            action = (
                f"this is not a valid {LOCK_FORMAT_VERSION} lock: check that this is the path "
                f"you meant to lock, and look at what it contains before you change anything, "
                f"because it may be other data or a lock in use "
                f"(see Operator Recovery in {_REFERENCE_URL})"
            )
    elif verdict != "contended" and insp.token is not None:
        owner = insp.owner or {}
        host = owner.get("host")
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
    elif stage_error is not None:
        detail = f"could not prepare the lock in {_locktmp_dir(lock_path)}: {stage_error}"
        action = (
            "other processes may be removing that directory at the same time, or this machine "
            "may see an outdated copy of it on a network drive: retry, or pass a longer timeout"
        )
    else:
        detail = "contended by another process"
        action = "retry, or pass a longer timeout"
    message = f"could not acquire lock {lock_path} within {timeout:g}s ({detail}); {action}"
    if last_denied is not None:
        if sys.platform == "win32" and isinstance(last_denied, PermissionError):
            message += f"; transient permission error: {last_denied}"
        else:
            message += (
                f"; the last attempt to publish the lock was refused with {last_denied}, which "
                f"was treated as contention because the lock belongs to this user"
            )
    return message


#
# ---- Unified Retirement Protocol (Rule 4) ----


def _check_release_inspection(path: Path, insp: _LockInspection, *, token: str) -> bool:
    if insp.kind in {"absent", "empty"}:
        # An empty directory at `path` means `owner-<token>.json` was already retired:
        # report False (`LockLostError`), never `OSError`.
        return False
    if insp.kind == "not_a_dir":
        raise NotADirectoryError(f"refusing to release lock path {path}: {insp.detail}")
    if insp.kind in {"unexpected", "io_error"}:
        raise OSError(f"refusing to release lock path {path}: {insp.detail}")
    return insp.token == token


def _verify_retire_receipt(locktmp: Path, retire_name: str, *, token: str) -> bool:
    """Return `True` if `.<name>.locktmp/<retire_name>` is our lost-reply retirement receipt."""
    for attempt in range(3):
        try:
            st_lt = _lstat_dir_or_recheck_smb(locktmp)
        except OSError as exc:
            if _is_linux_smb_transient_error(exc, locktmp) and attempt < 2:
                _revalidate_parent_dir(locktmp.parent)
                time.sleep(_WIN_RETRY_POLL_S)
                continue
            return False
        if _is_symlink_or_reparse_point(st_lt) or not stat.S_ISDIR(st_lt.st_mode):
            return False
        try:
            read_status, raw = _read_regular_file(locktmp / retire_name, _MAX_OWNER_BYTES)
        except OSError as exc:
            if _is_linux_smb_transient_error(exc, locktmp) and attempt < 2:
                _revalidate_parent_dir(locktmp)
                time.sleep(_WIN_RETRY_POLL_S)
                continue
            return False
        if read_status != "ok" or raw is None:
            return False
        info = _parse_owner_record(raw)
        return info is not None and info.get("token") == token
    return False


def _unlink_retire_receipt(locktmp: Path, retire_name: str) -> None:
    """Best-effort unlink of `retire-<attempt_id>.json` inside `.<name>.locktmp/`."""
    with contextlib.suppress(FileNotFoundError, OSError):
        _retry_win_permission(functools.partial(os.unlink, locktmp / retire_name))


def _finalize_lock_dir_after_retire(
    path: Path, *, owner_name: str, effective_deadline: float
) -> None:
    """
    Remove `<lock>` after retiring `owner-<token>.json`, raising `_ForeignEntriesLeftoverError`
    if `<lock>` cannot be removed solely because unexpected foreign entries remain inside it.
    """
    try:
        st = os.lstat(path)
    except (FileNotFoundError, OSError):
        return
    if _is_symlink_or_reparse_point(st) or not stat.S_ISDIR(st.st_mode):
        return
    try:
        if sys.platform == "win32":
            _retry_win_permission(
                functools.partial(os.rmdir, path),
                deadline=min(effective_deadline, time.monotonic() + 0.1),
            )
        else:
            os.rmdir(path)
        return
    except FileNotFoundError:
        return
    except OSError as exc:
        is_not_empty = (
            exc.errno in {errno.ENOTEMPTY, errno.EEXIST}
            or getattr(exc, "winerror", None) == _WIN_ERROR_DIR_NOT_EMPTY
        )
        if not is_not_empty:
            return
        try:
            entries = os.listdir(path)
        except OSError:
            return
        if not entries:
            with contextlib.suppress(OSError):
                os.rmdir(path)
            return
        foreign = [name for name in entries if not _is_linux_smb_silly_rename(name, path)]
        if not foreign:
            # Ephemeral Linux CIFS/SMB `.__smb*` silly-rename placeholders vanish automatically
            # once concurrent readers close their handles; retry `rmdir` briefly and leave any
            # remaining empty-dir cleanup to waiters.
            for _ in range(5):
                if (remaining := effective_deadline - time.monotonic()) <= 0:
                    return
                time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                try:
                    os.rmdir(path)
                    return
                except FileNotFoundError:
                    return
                except OSError:
                    continue
            return
        if any(_OWNER_FILE_RE.fullmatch(name) is not None for name in foreign):
            # A successor legitimately acquired `<lock>` right after our retirement.
            return
        shown = sorted(foreign)
        listed = ", ".join(repr(n) for n in shown[:10])
        if len(shown) > 10:
            listed += f" (+{len(shown) - 10} more)"
        raise _ForeignEntriesLeftoverError(
            exc.errno,
            f"released lock {path} (retired {owner_name}), but could not remove {path} "
            f"because unexpected foreign entries remain: {listed}",
            str(path),
        ) from exc


def _retire_via_direct_unlink(
    path: Path,
    *,
    owner_name: str,
    effective_deadline: float,
    has_receipt: Callable[[], bool] = lambda: False,
) -> bool:
    """
    Degraded full-filesystem / inaccessible-`.locktmp` release fallback:
    directly unlink our exact token-named `<lock>/owner-<token>.json`, then attempt
    `rmdir(<lock>)` and clean up empty `.<name>.locktmp/`.

    `has_receipt` tells whether an earlier retire rename of the same release ran after all.
    An unlink leaves no receipt: if it ran but reported `ENOENT`, this returns `False`.
    """
    target = path / owner_name
    smb_unlink_eio_attempted = False
    absence_rechecks = 0
    while True:
        unlink_started = False
        try:
            _require_real_dir(path, f"refusing to release lock path {path}: not a directory")
            unlink_started = True
            _retry_win_permission(
                functools.partial(os.unlink, target),
                deadline=effective_deadline,
            )
            break
        except FileNotFoundError:
            if smb_unlink_eio_attempted:
                # A previous Linux CIFS/SMB `os.unlink` executed `DELETE_ON_CLOSE` on the
                # server before returning `-EIO` (e.g. compound `Close unmatched open`).
                break
            if has_receipt():
                break
            if absence_rechecks < _LOSS_RECHECKS:
                # Stale answers must not end a release that still holds the lock.
                absence_rechecks += 1
                _drop_stale_dir_cache(path.parent, path)
                continue
            log.debug("Direct-unlink retire saw FileNotFoundError for %s", target)
            return False
        except OSError as exc:
            is_smb_eio = _is_linux_smb_transient_error(exc, path)
            is_smb_enotdir = (
                unlink_started
                and isinstance(exc, NotADirectoryError)
                and _is_linux_smb_filesystem(path)
            )
            if is_smb_eio or is_smb_enotdir:
                if unlink_started and is_smb_eio:
                    smb_unlink_eio_attempted = True
                remaining = effective_deadline - time.monotonic()
                if remaining > 0:
                    _revalidate_parent_dir(path.parent)
                    time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                    continue
                if smb_unlink_eio_attempted:
                    _revalidate_parent_dir(path)
                    try:
                        os.lstat(target)
                    except FileNotFoundError:
                        break
                    except OSError:
                        pass
            raise
    _finalize_lock_dir_after_retire(
        path, owner_name=owner_name, effective_deadline=effective_deadline
    )
    _try_remove_empty_locktmp(path)
    return True


def _retire_lock(
    path: Path,
    *,
    token: str,
    retry_deadline: float | None = None,
) -> bool:
    """
    Unified retirement protocol (Rule 4) for `MkdirLock.release()`, `release_mkdir_lock()`,
    and dead-owner reclaim.

    Moves `<lock>/owner-<token>.json` to `.<name>.locktmp/retire-<attempt_id>.json`,
    removes `<lock>` when empty, unlinks the receipt, removes `.<name>.locktmp/` when
    empty, and returns `True` iff this caller won. Token-named paths eliminate ABA races
    across remounts and inode reloads without `(st_dev, st_ino)` release binding. Falls
    back to direct token-safe `unlink` + `rmdir` if `.<name>.locktmp/` cannot be created
    or entered due to `ENOSPC`/`EDQUOT`/`EACCES`/`EPERM`.
    """
    with _serialize_in_process_release(path):
        now_mono = time.monotonic()
        cap = now_mono + _WIN_RETRY_S
        effective_deadline = cap if retry_deadline is None else min(cap, retry_deadline)
        owner_name = _owner_filename(token)
        attempt_id = _new_lock_token()
        retire_name = f"retire-{attempt_id}.json"
        locktmp = _locktmp_dir(path)
        vanish_retries = 0
        smb_rename_eio_retries = 0
        rename_tried = False  # It may have run on the server even if it reported an error.
        touched = False
        loss_rechecks = 0

        def confirm_loss() -> bool:
            """
            Return `False` the first `_LOSS_RECHECKS` times, after refreshing this client's view,
            so that stale or transient answers about `<lock>` are checked again before release
            reports a loss.
            """
            nonlocal loss_rechecks
            if loss_rechecks >= _LOSS_RECHECKS:
                return True
            loss_rechecks += 1
            _drop_stale_dir_cache(path.parent, path)
            return False

        def has_receipt() -> bool:
            """Whether a retire rename of this release ran although it reported an error."""
            if not rename_tried:
                return False
            _revalidate_parent_dir(locktmp)
            return _verify_retire_receipt(locktmp, retire_name, token=token)

        def release_in_place() -> bool:
            released = _retire_via_direct_unlink(
                path,
                owner_name=owner_name,
                effective_deadline=effective_deadline,
                has_receipt=has_receipt,
            )
            if released and rename_tried:
                _unlink_retire_receipt(locktmp, retire_name)
            return released

        try:
            while True:
                try:
                    insp = _retry_win_permission(
                        functools.partial(
                            _inspect_lock_path, path, raise_on_error=True, target_token=token
                        ),
                        deadline=effective_deadline,
                    )
                except OSError as exc:
                    if (
                        _is_linux_smb_transient_error(exc, path)
                        and (remaining := effective_deadline - time.monotonic()) > 0
                    ):
                        _revalidate_parent_dir(path.parent)
                        time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                        continue
                    raise
                if not _check_release_inspection(path, insp, token=token):
                    if has_receipt():
                        break
                    if not confirm_loss():
                        continue
                    log.debug(
                        "Retire inspection returned False for %s token=%s: kind=%s token_seen=%s",
                        path,
                        token,
                        insp.kind,
                        insp.token,
                    )
                    return False

                # Best-effort timestamp refresh and lock-dir check before creating `.locktmp/`
                # so `.locktmp/` sits empty for zero intervening syscalls before `os.rename()`.
                if not touched:
                    _touch_owner_file_best_effort(path, owner_name)
                    touched = True
                try:
                    _retry_win_permission(
                        functools.partial(
                            _require_real_dir,
                            path,
                            f"refusing to release lock path {path}: not a directory",
                        ),
                        deadline=effective_deadline,
                    )
                except FileNotFoundError:
                    if has_receipt():
                        break
                    if not confirm_loss():
                        continue
                    return False
                except OSError as exc:
                    if (
                        _is_linux_smb_transient_error(exc, path)
                        and (remaining := effective_deadline - time.monotonic()) > 0
                    ):
                        _revalidate_parent_dir(path.parent)
                        time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                        continue
                    raise

                try:
                    locktmp = _ensure_locktmp_dir(path)
                except OSError as exc:
                    if exc.errno in _SPACE_EXHAUSTED_ERRNOS or exc.errno == errno.ESTALE:
                        return release_in_place()
                    is_smb_eio = _is_linux_smb_transient_error(exc, path)
                    if (
                        _is_transient_denial(exc) or is_smb_eio
                    ) and time.monotonic() < effective_deadline:
                        if is_smb_eio:
                            _revalidate_parent_dir(path.parent)
                        else:
                            _try_remove_empty_locktmp(path)
                        time.sleep(
                            min(_WIN_RETRY_POLL_S, max(0.0, effective_deadline - time.monotonic()))
                        )
                        continue
                    if exc.errno in _LOCKTMP_FALLBACK_ERRNOS:
                        return release_in_place()
                    raise

                try:
                    rename_tried = True
                    os.rename(path / owner_name, locktmp / retire_name)
                except OSError as exc:
                    if exc.errno in _SPACE_EXHAUSTED_ERRNOS:
                        if _verify_retire_receipt(locktmp, retire_name, token=token):
                            break
                        return release_in_place()
                    is_smb_eio = _is_linux_smb_transient_error(exc, path)
                    is_smb_enotdir = isinstance(
                        exc, NotADirectoryError
                    ) and _is_linux_smb_filesystem(path)
                    if _is_transient_denial(exc) or is_smb_eio or is_smb_enotdir:
                        if is_smb_eio or is_smb_enotdir:
                            _revalidate_parent_dir(locktmp)
                            if _verify_retire_receipt(locktmp, retire_name, token=token):
                                break
                        if is_smb_eio:
                            # Do not unlink the record in place here. If a handle to it leaked,
                            # the delete stays pending inside `<lock>` and nobody can remove
                            # that directory. The rename works once the server gives up on
                            # the handle, so keep trying.
                            if smb_rename_eio_retries == 0:
                                effective_deadline = now_mono + _SMB_LEAKED_HANDLE_WAIT_S
                                if retry_deadline is not None:
                                    effective_deadline = min(effective_deadline, retry_deadline)
                            smb_rename_eio_retries += 1
                            _revalidate_parent_dir(path.parent)
                        elif is_smb_enotdir:
                            _revalidate_parent_dir(path.parent)
                        else:
                            _try_remove_empty_locktmp(path)
                        if (
                            sys.platform != "win32"
                            and exc.errno in _LOCKTMP_FALLBACK_ERRNOS
                            and locktmp.exists()
                            and not os.access(locktmp, os.W_OK | os.X_OK)
                        ):
                            return release_in_place()
                        if (remaining := effective_deadline - time.monotonic()) <= 0:
                            raise
                        # Back off to 0.25 s while a refusal on SMB lasts.
                        pause = _WIN_RETRY_POLL_S * min(max(smb_rename_eio_retries, 1), 25)
                        time.sleep(min(pause, remaining))
                        continue
                    if _is_locktmp_race_error(exc) or (
                        sys.platform == "win32" and isinstance(exc, FileExistsError)
                    ):
                        # A failed rename also makes an NFS client cache our owner file as
                        # missing, so refresh <lock> as well as `.locktmp` before looking.
                        _drop_stale_dir_cache(path.parent, locktmp, path)
                        # Guard #1 & #4: check lost-reply receipt first, else re-inspect <lock>.
                        if _verify_retire_receipt(locktmp, retire_name, token=token):
                            break
                        if vanish_retries == 0:
                            # The listing may be stale. Open the record once to make sure.
                            _smb_records.pop((str(path), token), None)
                        fresh = _inspect_lock_path(path, raise_on_error=True, target_token=token)
                        if _check_release_inspection(path, fresh, token=token):
                            vanish_retries += 1
                            _revalidate_parent_dir(path.parent)
                            # On SMB, refused renames can extend the time limit. Missing-file
                            # errors in between must not end the release before that.
                            if (
                                vanish_retries >= _LOCKTMP_RACE_RETRIES
                                and time.monotonic() >= effective_deadline
                            ):
                                raise OSError(
                                    errno.ENOENT,
                                    f"lock administration directory {locktmp} vanished during "
                                    f"release; lock {path} is still held (retry the release)",
                                    str(locktmp),
                                ) from exc
                            if vanish_retries > _SMB_PHANTOM_AFTER_RETRIES:
                                _replace_phantom_locktmp(path)
                            _locktmp_retry_backoff(vanish_retries - 1)
                            continue
                        if not confirm_loss():
                            continue
                        log.debug(
                            "Retire race re-inspection returned False for %s token=%s: "
                            "exc=%r kind=%s token_seen=%s",
                            path,
                            token,
                            exc,
                            fresh.kind,
                            fresh.token,
                        )
                        return False
                    if has_receipt():
                        break
                    raise
                break

            leftover_error: _ForeignEntriesLeftoverError | None = None
            try:
                _finalize_lock_dir_after_retire(
                    path, owner_name=owner_name, effective_deadline=effective_deadline
                )
            except _ForeignEntriesLeftoverError as exc:
                leftover_error = exc

            _unlink_retire_receipt(locktmp, retire_name)
            _try_remove_empty_locktmp(path)
            if leftover_error is not None:
                raise leftover_error
            return True
        finally:
            _try_remove_empty_locktmp(path)


def _release_checked(path: Path, *, token: str, retry_deadline: float | None = None) -> bool:
    """`_retire_lock()` with the cross-user hint attached to POSIX `PermissionError`."""
    try:
        return _retire_lock(path, token=token, retry_deadline=retry_deadline)
    except PermissionError as exc:
        if sys.platform == "win32":
            raise
        raise _with_cross_user_hint(exc, f"cannot release lock {path}") from exc


def _reclaim_dead_lock(
    lock_path: Path,
    inspection: _LockInspection,
    *,
    own_uid: int | None,
    deadline: float | None = None,
) -> Literal["reclaimed", "failed", "denied"]:
    """
    Retire a verified dead holder's `owner-<token>.json` via unified retirement (Rule 4).

    Enforces the sticky-parent (`S_ISVTX`) guard (Guard #9): on POSIX, refuses to touch
    another UID's `owner-<token>.json` when `lock_path.parent` has the sticky bit set and
    `own_uid != 0`.
    """
    if (token := inspection.token) is None:
        return "failed"
    if (
        sys.platform != "win32"
        and own_uid != 0
        and _parent_is_sticky(lock_path)
        and (
            _is_other_users_lock(inspection, own_uid)
            or (
                own_uid is not None
                and (overflow_uid := _linux_overflow_uid()) is not None
                and own_uid == overflow_uid
            )
        )
    ):
        return "denied"
    try:
        retired = _retire_lock(lock_path, token=token, retry_deadline=deadline)
    except OSError as exc:
        log.debug("Could not retire dead lock %s (token=%s): %s", lock_path, token, exc)
        if (
            sys.platform != "win32"
            and _is_transient_denial(exc)
            and _is_other_users_lock(inspection, own_uid)
        ):
            return "denied"
        return "failed"
    if retired:
        return "reclaimed"
    # Do not open the record of a new holder: on SMB that can disturb its release.
    cur = _inspect_lock_path(lock_path, defer_read=lambda _token: True)
    return "reclaimed" if cur.kind in {"absent", "empty"} else "failed"


#
# ---- Acquisition Helpers & Public Entry Points ----


_RECONCILE_ATTEMPTS = 3
_RECONCILE_POLL_S = 0.01


def _reconcile_lost_rename(
    path: Path, token: str, stage_stat: os.stat_result
) -> _LockInspection | None:
    """
    Reconcile a commit `os.rename()` that raised `ENOENT` after `stage_dir` vanished
    (lost NFSv3 `RENAME` reply or pruned stage).

    Returns the committed inspection if `path` holds our `token` and `(dev, ino)`, `None`
    if `path` is absent, empty (e.g., already retired), or held by another token, or raises
    `OSError` if our staged inode is present with an unreadable/corrupt record.
    """
    insp = _LockInspection(kind="absent")
    for attempt in range(_RECONCILE_ATTEMPTS):
        _revalidate_parent_dir(path.parent)
        insp = _inspect_lock_path(path, raise_on_error=True)
        same_inode = (
            stage_stat.st_ino != 0
            and insp.ino != 0
            and (insp.dev, insp.ino) == (stage_stat.st_dev, stage_stat.st_ino)
        )
        if insp.kind == "valid":
            return insp if insp.token == token else None
        if insp.kind not in {"unexpected", "io_error"} or not same_inode:
            return None
        if attempt + 1 < _RECONCILE_ATTEMPTS:
            time.sleep(_RECONCILE_POLL_S)
    raise OSError(
        f"could not confirm whether lock {path} was acquired: the lock path holds the staged "
        f"directory, but {insp.detail or 'its record is unreadable'}"
    )


@dataclass
class _AcquireState:
    path: Path
    timeout: float
    poll_interval: float
    reclaim_dead: bool
    fsync: bool
    retention_s: float
    deadline: float
    token: str = ""
    stage_dir: Path | None = None
    stage_stat: os.stat_result | None = None
    stage_consumed: bool = False
    rename_attempted: bool = False
    # Tokens of abandoned stages that may have been published although their rename failed.
    unsettled_tokens: list[str] = field(default_factory=list)
    post_deadline_reclaim_retries: int = 0
    post_deadline_empty_retries: int = 0
    last_refresh_mono: float = field(default_factory=time.monotonic)
    last_denied: OSError | None = None
    stage_error: OSError | None = None
    denied_while_absent: bool = False
    smb_denied_since: float | None = None
    retried_after_absent: bool = False
    retried_after_empty: bool = False
    rename_enoent_retries: int = 0
    restage_retries: int = 0
    reclaim_denied_logged: bool = False
    reclaim_denied_token: str | None = None
    on_linux_smb: bool | None = None
    smb_holder: str | None = None
    smb_holder_seen_mono: float = 0.0


def _stage_for_acquire(state: _AcquireState) -> tuple[str, Path, os.stat_result] | None:
    path = state.path
    stage_token = _new_lock_token()
    try:
        stage_dir, stage_stat = _prepare_stage_dir(
            path, stage_token, fsync=state.fsync, deadline=state.deadline
        )
    except _StageVanishedError as vanished:
        if not path.parent.is_dir():
            raise vanished.error from None
        state.stage_error = vanished.error
        return None
    except PermissionError as exc:
        if sys.platform == "win32":
            raise
        raise _with_cross_user_hint(exc, f"cannot stage lock {path}") from exc
    state.stage_error = None
    return stage_token, stage_dir, stage_stat


def _abandon_vanished_stage(state: _AcquireState) -> None:
    """
    Give up a stage that is gone. It may have become `<lock>`: a rename can run on the server
    and still report `ENOENT`, and one wrong "absent" about `<lock>` then hides that. So its
    token is kept, to adopt `<lock>` if it turns up there, or to release it on failure.
    """
    state.unsettled_tokens.append(state.token)
    state.rename_attempted = False
    state.stage_dir = None
    state.stage_stat = None


def _ensure_fresh_stage(state: _AcquireState) -> bool:
    if state.stage_dir is None or state.stage_stat is None:
        staged = _stage_for_acquire(state)
        if staged is None:
            return False
        state.token, state.stage_dir, state.stage_stat = staged
        state.last_refresh_mono = time.monotonic()
        return True
    if (time.monotonic() - state.last_refresh_mono) >= _STAGE_REFRESH_INTERVAL_S:
        if not _touch_dir_nofollow(state.stage_dir):
            _abandon_vanished_stage(state)
            return False
        state.last_refresh_mono = time.monotonic()
    return True


def _build_timeout_error(state: _AcquireState, insp: _LockInspection | None) -> LockTimeoutError:
    if insp is None:
        insp = _inspect_lock_path(state.path)
    verdict = _judge_holder_at_timeout(insp, state.path)
    return LockTimeoutError(
        _format_timeout_message(
            state.path,
            state.timeout,
            insp,
            time.time(),
            verdict=verdict,
            reclaim_dead=state.reclaim_dead,
            reclaim_denied=insp.token is not None and insp.token == state.reclaim_denied_token,
            last_denied=state.last_denied,
            stage_error=state.stage_error,
        ),
        lock_path=state.path,
        holder_token=insp.token if insp.kind == "valid" else None,
        holder_state=_HOLDER_STATES[verdict],
    )


def _finish_acquisition(state: _AcquireState) -> MkdirLock:
    """
    Complete post-commit handoff while keeping `state.rename_attempted = True` armed so any
    exception or interrupt before `acquire_mkdir_lock()` returns enters outer rollback.
    """
    state.stage_consumed = True
    lease = MkdirLock(lock_path=state.path, token=state.token)
    _touch_dir_nofollow(state.path)
    _maybe_prune_expired_sidecars(state)
    _try_remove_empty_locktmp(state.path)
    return lease


def _rollback_failed_acquire(state: _AcquireState, exc: BaseException) -> None:
    """Release `<lock>` if it holds, or may hold, a token of this call."""
    # All attempts share one limit, so that a refused rename on SMB cannot delay the caller's
    # exception by several times 60 s.
    give_up_at = time.monotonic() + _SMB_LEAKED_HANDLE_WAIT_S
    tried: str | None = None
    if state.rename_attempted and state.stage_stat is not None:
        tried = state.token
        if _rollback_token(state.path, tried, exc, give_up_at=give_up_at):
            return
    if (token := _find_unsettled_token(state)) not in {None, tried}:
        assert token is not None
        _rollback_token(state.path, token, exc, give_up_at=give_up_at)


def _find_unsettled_token(state: _AcquireState) -> str | None:
    """
    The unsettled token that `<lock>` holds, or `None`. If `<lock>` cannot be inspected, returns
    the latest one, so that the attempt to release it reports the problem.
    """
    if not state.unsettled_tokens:
        return None
    insp = _inspect_lock_path(state.path)
    for attempt in range(1 + _LOSS_RECHECKS):
        if attempt > 0:
            _drop_stale_dir_cache(state.path.parent, state.path)
            insp = _inspect_lock_path(state.path)
        if insp.token in state.unsettled_tokens:
            return insp.token
        if insp.kind == "valid":
            return None
    if insp.kind == "unexpected":
        # Such as our record next to a foreign file.
        with contextlib.suppress(OSError):
            names = set(os.listdir(state.path))
            return next((t for t in state.unsettled_tokens if _owner_filename(t) in names), None)
    return state.unsettled_tokens[-1] if insp.kind in {"unexpected", "io_error"} else None


def _rollback_token(path: Path, token: str, exc: BaseException, *, give_up_at: float) -> bool:
    """Release `token` if `<lock>` holds it. Returns whether it did."""
    cleanup_error: OSError | None = None
    for attempt in range(_RECONCILE_ATTEMPTS):
        try:
            return _release_checked(path, token=token, retry_deadline=give_up_at)
        except OSError as release_exc:
            cleanup_error = release_exc
            if attempt + 1 < _RECONCILE_ATTEMPTS:
                time.sleep(_RECONCILE_POLL_S)
    note = (
        f"lock {path} may still hold this process's record (token={token}): "
        f"other processes wait until this process exits, or until "
        f"release_mkdir_lock({str(path)!r}, token={token!r}) releases it"
    )
    log.warning("Could not undo a failed acquisition: %s (%s)", note, cleanup_error)
    exc.add_note(note)
    return False


def _inspect_as_waiter(state: _AcquireState) -> _LockInspection:
    """
    Inspect `<lock>` during acquire. On Linux SMB mounts, do not read the record of a holder
    first seen less than 2 s ago, unless the timeout is shorter or has passed.
    """
    if state.on_linux_smb is None:
        state.on_linux_smb = _is_linux_smb_filesystem(state.path)

    def defer_read(token: str) -> bool:
        if (
            token == state.token
            or token in state.unsettled_tokens
            or state.timeout < _SMB_READ_DELAY_S
        ):
            return False
        now = time.monotonic()
        if token != state.smb_holder:
            state.smb_holder, state.smb_holder_seen_mono = token, now
        return now < min(state.smb_holder_seen_mono + _SMB_READ_DELAY_S, state.deadline)

    return _inspect_lock_path(state.path, defer_read=defer_read if state.on_linux_smb else None)


def _is_own_committed_inspection(state: _AcquireState, insp: _LockInspection) -> bool:
    """Whether `<lock>` holds a record of this call. Adopts an unsettled earlier one."""
    if insp.kind != "valid" or insp.token is None:
        return False
    if insp.token == state.token:
        return True
    if insp.token not in state.unsettled_tokens:
        return False
    if state.stage_dir is not None:
        with contextlib.suppress(OSError):
            _remove_flat_dir(state.stage_dir, owner_file=_owner_filename(state.token))
    # It stays in `unsettled_tokens`, so that an interrupt from here on still releases it.
    state.token = insp.token
    return True


def _recheck_smb_not_a_dir(state: _AcquireState, insp: _LockInspection) -> _LockInspection:
    """
    Inspect `<lock>` again while a Linux SMB mount says it is not a directory.

    Waits up to `_SMB_NOT_A_DIR_RECHECK_S`, but never past the caller's deadline. If the
    deadline comes first, the answer may still be wrong, so it is returned as `io_error`:
    `acquire` then times out instead of raising `NotADirectoryError`. Returns at once for other
    results, other filesystems, and symlinks.
    """
    if (
        insp.kind != "not_a_dir"
        or not _is_linux_smb_filesystem(state.path)
        or state.path.is_symlink()
    ):
        return insp
    give_up = min(state.deadline, time.monotonic() + _SMB_NOT_A_DIR_RECHECK_S)
    while (
        insp.kind == "not_a_dir"
        and not state.path.is_symlink()
        and (remaining := give_up - time.monotonic()) > 0
    ):
        time.sleep(min(5 * _WIN_RETRY_POLL_S, remaining))
        _revalidate_parent_dir(state.path.parent)
        insp = _inspect_as_waiter(state)
    if insp.kind == "not_a_dir" and not state.path.is_symlink() and give_up == state.deadline:
        return _LockInspection(
            kind="io_error",
            detail=f"{insp.detail}, but an SMB mount can say so wrongly for up to "
            f"{_SMB_NOT_A_DIR_RECHECK_S:g} s, and the timeout ended before that",
        )
    return insp


def _try_commit_stage(
    state: _AcquireState,
) -> tuple[
    Literal["committed", "contended", "restage", "retry_now", "win_absent_sleep"],
    _LockInspection | None,
]:
    """Run one atomic `os.rename(stage_dir, lock_path)` and classify its outcome."""
    assert state.stage_dir is not None and state.stage_stat is not None
    try:
        state.rename_attempted = True
        os.rename(state.stage_dir, state.path)
    except FileNotFoundError:
        _drop_stale_dir_cache(state.path.parent, _locktmp_dir(state.path))
        if not state.path.parent.is_dir():
            raise  # The rename may have run, so the outer cleanup checks.
        committed = _reconcile_lost_rename(state.path, state.token, state.stage_stat)
        if committed is not None:
            return "committed", committed
        if not state.stage_dir.exists():
            _abandon_vanished_stage(state)
            return "restage", None
        if state.rename_enoent_retries < 3:
            # Shared/virtualized mounts (such as 9p) can surface a transient `ENOENT` on
            # `rename(stage, lock)` while both `<parent>` and `stage` remain intact.
            state.rename_enoent_retries += 1
            state.rename_attempted = False
            if state.rename_enoent_retries > 1:
                time.sleep(_WIN_RETRY_POLL_S)
            return "retry_now", None
        state.rename_attempted = False
        raise
    except NotADirectoryError as exc:
        if _is_linux_smb_filesystem(state.path):
            # Linux CIFS/SMB3 (`cifs_rename2`) can return `ENOTDIR` on a contended
            # directory-to-directory rename when the target dentry cache is stale or
            # a reused server inode briefly collides with an unlinked regular file.
            _revalidate_parent_dir(state.path.parent)
            insp = _recheck_smb_not_a_dir(state, _inspect_as_waiter(state))
            if _is_own_committed_inspection(state, insp):
                state.rename_attempted = True
                return "committed", insp
            if insp.kind != "not_a_dir":
                state.rename_attempted = False
                state.last_denied = exc
                return "contended", insp
        if state.stage_dir.exists():
            state.rename_attempted = False
        raise
    except OSError as exc:
        if isinstance(exc, FileExistsError) or exc.errno in {errno.ENOTEMPTY, errno.EEXIST}:
            state.rename_attempted = False
            return "contended", None
        if isinstance(exc, PermissionError) and sys.platform == "win32":
            # Audit A: inspect immediately instead of trapping inside a deadline spin loop.
            win_insp = _inspect_as_waiter(state)
            if _is_own_committed_inspection(state, win_insp):
                return "committed", win_insp
            state.rename_attempted = False
            if win_insp.kind == "not_a_dir":
                raise NotADirectoryError(f"{win_insp.detail}: {state.path}") from exc
            state.last_denied = exc
            if win_insp.kind == "absent":
                return "win_absent_sleep", win_insp
            return "contended", win_insp
        is_smb_eio = _is_linux_smb_transient_error(exc, state.path)
        if _is_transient_denial(exc) or is_smb_eio:
            if is_smb_eio:
                _revalidate_parent_dir(state.path.parent)
            insp = _inspect_as_waiter(state)
            if _is_own_committed_inspection(state, insp):
                return "committed", insp
            state.rename_attempted = False
            if insp.kind == "absent":
                if not isinstance(exc, PermissionError):
                    state.last_denied = exc
                    return "contended", insp
                if _is_linux_smb_filesystem(state.path):
                    # Samba also refuses this rename while a process on this mount has the
                    # previous `<lock>` open, so only a lasting refusal is a permission problem.
                    now = time.monotonic()
                    if state.smb_denied_since is None:
                        state.smb_denied_since = now
                    if now - state.smb_denied_since < _SMB_DENIED_GRACE_S:
                        state.last_denied = exc
                        return "contended", insp
                    raise _with_cross_user_hint(exc, f"cannot publish lock {state.path}") from exc
                if state.denied_while_absent:
                    raise _with_cross_user_hint(exc, f"cannot publish lock {state.path}") from exc
                state.denied_while_absent = True
                return "retry_now", insp
            if isinstance(exc, PermissionError) and _is_other_users_lock(
                insp, state.stage_stat.st_uid
            ):
                raise _with_cross_user_hint(
                    exc, f"cannot publish lock {state.path}: it belongs to uid {insp.uid}"
                ) from exc
            state.last_denied = exc
            return "contended", insp
        # Leave `state.rename_attempted = True` so outer cleanup reconciles ambiguous errors (EIO).
        raise
    return "committed", None


def _handle_contention(
    state: _AcquireState, insp: _LockInspection | None
) -> tuple[Literal["committed", "retry_now", "sleep"], _LockInspection]:
    """Handle one contention cycle after `os.rename()` did not commit."""
    assert state.stage_stat is not None
    state.denied_while_absent = False
    state.rename_enoent_retries = 0
    state.restage_retries = 0
    if insp is None:
        insp = _inspect_as_waiter(state)
    insp = _recheck_smb_not_a_dir(state, insp)

    if _is_own_committed_inspection(state, insp):
        # Lost-reply `EEXIST`/`ENOTEMPTY`: our staged rename already committed at `state.path`.
        state.rename_attempted = True
        return "committed", insp

    if insp.kind == "not_a_dir":
        raise NotADirectoryError(f"{insp.detail}: {state.path}")

    if insp.kind == "absent":
        state.retried_after_empty = False
        if time.monotonic() >= state.deadline:
            raise _build_timeout_error(state, insp) from None
        if not state.retried_after_absent:
            state.retried_after_absent = True
            return "retry_now", insp
        # `rename` found a lock twice in a row that inspection cannot see.
        _drop_stale_dir_cache(state.path.parent, state.path)
        return "sleep", insp

    state.retried_after_absent = False
    state.smb_denied_since = None

    if insp.kind == "empty":
        # Guard #5 (platform-agnostic): remove unlocked empty `<lock>`. Retry immediately
        # only when removal succeeded (at most once consecutively before sleeping, matching
        # the `"absent"` branch); sleep if `rmdir` failed (e.g. `EBUSY` mount point or
        # Windows open handle) instead of spinning at 100% CPU.
        removed = _try_rmdir_empty_lock(state.path)
        if not removed:
            state.retried_after_empty = False
            # `rename` and `rmdir` both found a lock whose record inspection cannot see.
            _drop_stale_dir_cache(state.path.parent, state.path)
            return "sleep", insp
        if time.monotonic() < state.deadline:
            if not state.retried_after_empty:
                state.retried_after_empty = True
                return "retry_now", insp
            return "sleep", insp
        if state.post_deadline_empty_retries < 1:
            state.post_deadline_empty_retries += 1
            return "retry_now", insp
        return "sleep", insp

    state.retried_after_empty = False

    if (
        sys.platform != "win32"
        and insp.kind == "valid"
        and _is_other_users_lock(insp, state.stage_stat.st_uid)
        and _locktmp_shuts_out_holder(state.path, insp)
    ):
        raise PermissionError(
            errno.EACCES,
            f"cannot wait for lock {state.path}: it belongs to uid {insp.uid}, who could not "
            f"release it while this process waits ({_CROSS_USER_HINT})",
            str(_locktmp_dir(state.path)),
        )

    if insp.kind == "unread":
        # `acquire_mkdir_lock()` does not time out on this result: past the deadline, the next
        # inspection reads the record.
        return "sleep", insp

    if insp.kind == "io_error":
        log.debug("Could not inspect lock path %s: %s", state.path, insp.detail)
        _drop_stale_dir_cache(state.path.parent, state.path)
        return "sleep", insp

    if insp.kind == "unexpected":
        log.debug("Refusing to reclaim lock path %s: %s", state.path, insp.detail)
        return "sleep", insp

    if (
        state.reclaim_dead
        and insp.owner is not None
        and _probe_owner_liveness(insp.owner, lock_path=state.path, token=insp.token) is False
    ):
        outcome = _reclaim_dead_lock(
            state.path,
            insp,
            own_uid=state.stage_stat.st_uid,
            deadline=state.deadline,
        )
        if outcome == "denied":
            state.reclaim_denied_token = insp.token
            if not state.reclaim_denied_logged:
                state.reclaim_denied_logged = True
                log.warning(
                    "Cannot reclaim lock %s from dead owner pid=%s: permission denied (%s)",
                    state.path,
                    insp.owner.get("pid"),
                    _CROSS_USER_HINT,
                )
        elif outcome == "reclaimed":
            if time.monotonic() < state.deadline:
                return "retry_now", insp
            if state.post_deadline_reclaim_retries < 1:
                state.post_deadline_reclaim_retries += 1
                return "retry_now", insp

    return "sleep", insp


def acquire_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_S,
    poll_interval: float = DEFAULT_LOCK_POLL_INTERVAL_S,
    reclaim_dead: bool = True,
    make_parents: bool = False,
    fsync: bool = True,
) -> MkdirLock:
    """
    Acquire an exclusive directory lock at `lock_path` and return a bound `MkdirLock`.

    Stages `.<name>.locktmp/stage-<token>/owner-<token>.json`, flushes it to storage by
    default (`fsync=True`), publishes it to `lock_path` in one atomic `os.rename()`,
    refreshes `lock_path`'s mtime on commit, periodically prunes expired sidecars (skipped
    when `timeout=0`), and removes `.<name>.locktmp/` whenever empty. The lock is not
    reentrant. For hot local state, prefer SQLite (WAL mode), another transactional
    database, or a single-writer daemon; see:
    https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md

    Args:
        lock_path: Target directory path representing the mutex.
        timeout: Maximum seconds to wait in the contention loop before raising
            `LockTimeoutError` (finite and non-negative; `0` makes one attempt). Bounds
            the contention retry loop, not a single blocked kernel or NFS/SMB syscall.
        poll_interval: Mean seconds to sleep between contention retries (jittered to
            0.5x–1.5x). Must be finite and non-negative.
        reclaim_dead: When `True` (default), automatically reclaim a lock whose owner is
            strictly proven dead on this machine and in this PID namespace (in this boot,
            or in an earlier boot on verified local filesystems on macOS and Linux's
            initial PID namespace when the token predates this boot). Cold-booted Linux
            and macOS VM or container clones with distinct kernel `boot_id` UUIDs fail
            closed on shared mounts; Windows VMs (which lack a kernel boot UUID) and live
            RAM-snapshot-cloned VMs or `CRIU` restores sharing a mount under an identical
            `boot_id` must use unique machine IDs (or hostnames) or pass
            `reclaim_dead=False`. Object-store (`gcsfuse`, `s3fs`, `rclone mount`) and
            SFTP (`sshfs`) FUSE mounts are unsupported. Pass `False` for operator-only
            mode.
        make_parents: When `True`, create missing parent directories (default `False`).
        fsync: When `True` (default), flush `owner-<token>.json` and `stage-<token>/` to
            storage before committing `os.rename()` so a power cut on delayed-allocation
            filesystems (such as ext4) cannot leave a zero-length record. Pass `False` to
            opt out in fast try-lock loops.

    Returns:
        A `MkdirLock` handle (`lock_path`, `token`, `released`) bound to this acquisition
        and process.

    Raises:
        ValueError: On invalid `lock_path`, `timeout`, or `poll_interval`.
        FileNotFoundError: If `<parent>` does not exist and `make_parents=False`.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is a symlink, NTFS
            junction/reparse point, or regular file. Linux SMB mounts can report a regular
            file or a refused permission wrongly for up to 2 s, so with a shorter `timeout`
            these raise `LockTimeoutError` there.
        LockTimeoutError: If the lock remains contended, unreadable, or unexpected past
            `timeout`.
        PermissionError: On POSIX permission failure or cross-user `.locktmp/` shutout.
        OSError: On other unrecoverable filesystem errors.
    """
    path = _validate_lock_path(lock_path)
    _validate_timing(timeout, poll_interval)
    if not path.parent.is_dir():
        if not make_parents:
            raise FileNotFoundError(
                errno.ENOENT,
                "lock parent directory does not exist (pass make_parents=True to create it)",
                str(path.parent),
            )
        path.parent.mkdir(parents=True, exist_ok=True)

    state = _AcquireState(
        path=path,
        timeout=timeout,
        poll_interval=poll_interval,
        reclaim_dead=reclaim_dead,
        fsync=fsync,
        retention_s=max(_SIDECAR_RETENTION_S, timeout + _SIDECAR_RETENTION_S),
        deadline=time.monotonic() + timeout,
    )

    try:
        while True:
            if not _ensure_fresh_stage(state):
                if (remaining := state.deadline - time.monotonic()) <= 0:
                    raise _build_timeout_error(state, None) from None
                if state.restage_retries > 0:
                    time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                state.restage_retries += 1
                continue

            outcome, insp = _try_commit_stage(state)
            if outcome == "committed":
                return _finish_acquisition(state)
            if outcome == "restage":
                if (remaining := state.deadline - time.monotonic()) <= 0:
                    raise _build_timeout_error(state, None) from None
                if state.restage_retries > 0:
                    time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                state.restage_retries += 1
                continue
            if outcome == "retry_now":
                continue
            if outcome == "win_absent_sleep":
                if (remaining := state.deadline - time.monotonic()) <= 0:
                    raise _build_timeout_error(state, insp) from None
                time.sleep(min(_WIN_RETRY_POLL_S, remaining))
                continue

            action, insp = _handle_contention(state, insp)
            if action == "committed":
                return _finish_acquisition(state)
            if action == "retry_now":
                continue
            if time.monotonic() >= state.deadline and insp.kind != "unread":
                raise _build_timeout_error(state, insp) from None
            remaining = state.deadline - time.monotonic()
            if remaining > 0 and state.poll_interval > 0:
                time.sleep(min(state.poll_interval * _poll_jitter(), remaining))
    except BaseException as exc:
        _rollback_failed_acquire(state, exc)
        raise
    finally:
        if not state.stage_consumed and state.stage_dir is not None:
            with contextlib.suppress(OSError):
                _remove_flat_dir(state.stage_dir, owner_file=_owner_filename(state.token))
            _try_remove_empty_locktmp(state.path)


def release_mkdir_lock(lock_path: str | os.PathLike[str], *, token: str) -> bool:
    """
    Release the acquisition of `lock_path` identified by `token`.

    Use this for deliberate cross-process operator recovery after confirming out of band
    that the holder process named in `<lock_path>/owner-<token>.json` (or
    `LockTimeoutError.holder_token`) is no longer running. Always pass the token of the
    holder you verified—never a freshly re-read token.

    Moves `owner-<token>.json` out to `.<name>.locktmp/retire-<attempt_id>.json` (falling
    back to direct token-safe `unlink` if `.locktmp` cannot be created due to `ENOSPC`,
    `EDQUOT`, `EACCES`, or `EPERM`), removes `<lock_path>` if empty, unlinks the receipt,
    and removes `.<name>.locktmp/` if empty. Stale, duplicate, or wrong-token calls return
    `False` without touching any successor. If unexpected foreign entries remain inside
    `<lock_path>`, `owner-<token>.json` is still retired cleanly before raising `OSError`
    listing the leftovers. Full specification:
    https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md

    Args:
        lock_path: Directory lock path to release.
        token: The acquisition token to release (required).

    Returns:
        `True` if this call retired `token`; `False` if `lock_path` no longer held it.
        Repeated wrong answers from a network filesystem can also cause `False`; calling
        this again is safe. On Linux SMB, a record that another process left open can make
        a release take up to 60 s.

    Raises:
        ValueError: If `lock_path` has an invalid name or `token` fails the token grammar.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is a symlink, reparse
            point, or non-directory.
        PermissionError: On POSIX permission failure after bounded retry.
        OSError: On other filesystem failures, unexpected content, or foreign entries
            blocking removal of `<lock_path>` after retiring `token`.
    """
    path = _validate_lock_path(lock_path)
    if not _is_valid_token(token):
        raise ValueError(f"invalid lock token: {token!r}")
    return _release_checked(path, token=token)


@contextlib.contextmanager
def mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_S,
    poll_interval: float = DEFAULT_LOCK_POLL_INTERVAL_S,
    reclaim_dead: bool = True,
    make_parents: bool = False,
    fsync: bool = True,
) -> Generator[MkdirLock, None, None]:
    """
    Hold an exclusive advisory directory lock at `lock_path` for the `with` block.

    Built for everyday lower-bandwidth cross-process file locking in CLIs, developer
    tools, and coding-agent apps across local and shared/virtualized mounts; for hot local
    state, prefer SQLite (WAL mode) or a transactional database. Yields a `MkdirLock`
    (`lock_path`, `token`, `released`, `release()`); calling `release()` early inside the
    block (or from a same-thread signal handler) ends the critical section cleanly without
    a duplicate release or spurious `LockLostError` on block exit. A forked child skips
    release on block unwind, leaving the parent's lock intact. If the `with` body raises
    and release also fails with `OSError`, the body's exception propagates with a recovery
    note attached via `add_note()`. Full specification:
    https://github.com/jlevy/strif/blob/master/docs/mkdir-lock-reference.md

    Args:
        lock_path: Target directory path representing the mutex.
        timeout: Maximum seconds to wait in the contention loop before raising
            `LockTimeoutError`.
        poll_interval: Mean seconds to sleep between contention retries.
        reclaim_dead: Whether to automatically reclaim proven-dead local holders
            (default `True`). Pass `False` for operator-only mode, or whenever Windows
            VM clones without `sysprep` or live RAM-snapshot-cloned VMs / `CRIU` restores
            share a mount without unique machine IDs (or hostnames). Object-store
            (`gcsfuse`, `s3fs`, `rclone mount`) and SFTP (`sshfs`) FUSE mounts are
            unsupported.
        make_parents: Whether to create missing parent directories (default `False`).
        fsync: Whether to flush staged files/directories before committing (default
            `True` for ext4 power-cut safety; pass `False` to opt out in try-lock loops).

    Raises:
        ValueError: On invalid `lock_path`, `timeout`, or `poll_interval`.
        FileNotFoundError: If `<parent>` is missing and `make_parents=False`.
        NotADirectoryError: If `lock_path` or `.<name>.locktmp` is a symlink, NTFS
            junction/reparse point, or regular file.
        LockTimeoutError: If acquisition times out.
        LockLostError: On normal exit if the lock was lost externally.
        OSError: On filesystem errors during acquisition or normal-exit release.
    """
    lease = acquire_mkdir_lock(
        lock_path,
        timeout=timeout,
        poll_interval=poll_interval,
        reclaim_dead=reclaim_dead,
        make_parents=make_parents,
        fsync=fsync,
    )
    try:
        yield lease
    except BaseException as body_exc:
        try:
            released = lease._release_for_context_exit()  # pyright: ignore[reportPrivateUsage]
        except OSError as exc:
            log.warning(
                "Failed to release directory lock %s after body exception: %s",
                lease.lock_path,
                exc,
                exc_info=True,
            )
            body_exc.add_note(
                f"failed to release lock {lease.lock_path} (token={lease.token}) after the "
                f"exception above ({exc}); if the lock remains held, release it with "
                f"release_mkdir_lock({str(lease.lock_path)!r}, token={lease.token!r})"
            )
        else:
            if not released:
                log.warning(
                    "lock %s was no longer held by this acquisition at release "
                    "(token=%s): another process released or reclaimed it, or it was "
                    "removed by hand, so the critical section may not have been exclusive",
                    lease.lock_path,
                    lease.token,
                )
        raise
    if not lease._release_for_context_exit():  # pyright: ignore[reportPrivateUsage]
        raise LockLostError(
            f"lock {lease.lock_path} was no longer held by this acquisition at release "
            f"(token={lease.token}): another process released or reclaimed it, or it was "
            f"removed by hand, so the critical section may not have been exclusive",
            lock_path=lease.lock_path,
            token=lease.token,
        )
