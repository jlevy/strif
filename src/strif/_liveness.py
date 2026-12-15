"""
Internal pure-stdlib scoped process identity and liveness helpers.

Determines whether a recorded local lock owner `(host, boot_id, pidns, pid,
create_time, start_ticks)` is alive, proven dead, or unknown (fail-closed
`None`) using only Python standard library modules on Linux, macOS, and Windows.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import math
import os
import platform
import struct
import sys
import time
from pathlib import Path
from typing import Any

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
def local_boot_id() -> str | None:
    """
    Return an identifier for the current OS boot session, or `None` if unavailable.
    """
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


def boot_ids_match(recorded: str | None, current: str | None) -> bool:
    """
    Compare two boot identifiers, tolerating ±5s jitter on `boot:<int>` fallbacks.
    """
    if recorded is None or current is None:
        return False
    if recorded == current:
        return True
    if recorded.startswith(_BOOT_PREFIX) and current.startswith(_BOOT_PREFIX):
        with contextlib.suppress(ValueError):
            delta = abs(int(recorded[len(_BOOT_PREFIX) :]) - int(current[len(_BOOT_PREFIX) :]))
            return delta <= _BOOT_FALLBACK_TOLERANCE_S
    return False


def local_pidns() -> str | None:
    """
    Return the current Linux PID namespace identifier, or `None` on other platforms.
    """
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            return os.readlink("/proc/self/ns/pid") or None
    return None


def linux_boot_time_s() -> int | None:
    """
    Read `btime` from `/proc/stat` without caching so NTP steps are reflected.
    """
    with contextlib.suppress(OSError, ValueError, IndexError):
        for line in Path("/proc/stat").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("btime "):
                return int(line.split()[1])
    return None


def parse_linux_proc_stat(
    raw: str, *, clk_tck: int, boot_time_s: int | None
) -> tuple[bool, float | None, int | None] | None:
    """
    Parse `/proc/<pid>/stat` into `(alive, create_time_s, start_ticks)`.
    """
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


def platform_pid_info(pid: int) -> tuple[bool, float | None, int | None] | None:
    """
    Query platform process state as `(alive, create_time_s, start_ticks)`, or `None`.
    """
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
        return parse_linux_proc_stat(raw, clk_tck=clk, boot_time_s=linux_boot_time_s())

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


def process_identity_times(pid: int) -> tuple[float | None, int | None]:
    """
    Return `(create_time_s, start_ticks)` for a live local PID, or `(None, None)`.
    """
    info = platform_pid_info(pid)
    return (info[1], info[2]) if (info is not None and info[0]) else (None, None)


def probe_local_pid(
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
    info = platform_pid_info(pid)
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


def probe_owner_liveness(owner: dict[str, object]) -> bool | None:
    """
    Check whether a serialized owner record belongs to a live local process.

    Returns `False` only when the owner is strictly proven dead within the
    current `(host, boot_id, pidns, pid, start_ticks/create_time)` scope.
    Any missing, malformed, remote, or mismatched scope fails closed (`None`).
    """
    raw_host = owner.get("host")
    if not isinstance(raw_host, str) or not raw_host or raw_host != platform.node():
        return None
    cur_boot, raw_boot = local_boot_id(), owner.get("boot_id")
    rec_boot = raw_boot if isinstance(raw_boot, str) and raw_boot else None
    if cur_boot is None or not boot_ids_match(rec_boot, cur_boot):
        return None
    cur_pidns, raw_pidns = local_pidns(), owner.get("pidns")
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
    return probe_local_pid(raw_pid, expected_create_time=ct, expected_start_ticks=ticks)


def is_current_process_owner(owner: dict[str, object]) -> bool:
    """
    Return `True` only when `owner` is strictly proven to belong to this live process.
    """
    raw_host = owner.get("host")
    if not isinstance(raw_host, str) or not raw_host or raw_host != platform.node():
        return False
    raw_pid = owner.get("pid")
    if isinstance(raw_pid, bool) or not isinstance(raw_pid, int) or raw_pid != os.getpid():
        return False
    cur_boot, raw_boot = local_boot_id(), owner.get("boot_id")
    rec_boot = raw_boot if isinstance(raw_boot, str) and raw_boot else None
    if cur_boot is None or not boot_ids_match(rec_boot, cur_boot):
        return False
    cur_pidns, raw_pidns = local_pidns(), owner.get("pidns")
    rec_pidns = raw_pidns if isinstance(raw_pidns, str) and raw_pidns else None
    if sys.platform.startswith("linux"):
        if rec_pidns is None or cur_pidns is None or rec_pidns != cur_pidns:
            return False
    elif rec_pidns != cur_pidns:
        return False
    cur_ct, cur_ticks = process_identity_times(os.getpid())
    raw_ticks = owner.get("start_ticks")
    rec_ticks = (
        raw_ticks
        if isinstance(raw_ticks, int) and not isinstance(raw_ticks, bool) and raw_ticks >= 0
        else None
    )
    if cur_ticks is not None and rec_ticks is not None:
        return cur_ticks == rec_ticks
    raw_ct = owner.get("create_time")
    rec_ct: float | None = None
    if isinstance(raw_ct, (int, float, str)) and not isinstance(raw_ct, bool):
        with contextlib.suppress(ValueError, OverflowError):
            parsed = float(raw_ct)
            rec_ct = parsed if math.isfinite(parsed) else None
    if cur_ct is not None and rec_ct is not None:
        return abs(cur_ct - rec_ct) <= _CREATE_TIME_TOLERANCE_S
    return False
