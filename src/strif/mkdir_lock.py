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
    generalizes that philosophy to arbitrary multi-file critical sections: it
    stages `.<name>.stage-<token>/owner.json` and publishes it to `lock_path`
    in one atomic `os.rename()` syscall, quarantines strictly proven-dead local
    holders into non-empty `.<name>.stale-<token>` tombstones protected by
    `.reclaiming-<24hex>` hazard guards (using pure-stdlib
    `(host, boot_id, pidns, pid, start_ticks/create_time)` liveness), and fails
    closed on live, remote, or ambiguous owners. Pass `reclaim_dead=False` for
    Git-style operator-only mode.

Boundaries & preconditions:
    - Exclusive ownership: POSIX `rename(non_empty_dir, empty_dir)` overwrites
      an existing **empty** directory, whereas renaming onto a non-empty
      directory fails atomically with `ENOTEMPTY`/`EEXIST`. This module
      exclusively owns `lock_path` and `<lock_path>/owner.json`; never create a
      bare empty directory at `lock_path`, delete `owner.json`, or place other
      files inside `lock_path`.
    - Parent directories: `acquire_mkdir_lock()` and `mkdir_lock()` auto-create
      missing parent directories (`mkdir(parents=True, exist_ok=True)`), unlike
      `atomic_output_file()` which defaults to `make_parents=False`.
    - Not for object-store FUSE mounts (`gcsfuse`, `s3fs`), which lack atomic
      directory rename. Use `mkdir_lock` as the default filesystem mutex on
      both local and shared POSIX mounts; for high-frequency single-host
      coordination prefer a single-writer daemon or SQLite, and for object
      storage or high-frequency multi-host writes use a database or
      object-store conditional writes.

Full primary-source research and protocol details:
    https://github.com/jlevy/strif/blob/master/docs/file-locking.md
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
import sys
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, TypeVar, cast

from ._liveness import (
    is_current_process_owner,
    local_boot_id,
    local_pidns,
    probe_owner_liveness,
    process_identity_times,
)

__all__ = (
    "DEFAULT_LOCK_TIMEOUT_S",
    "DEFAULT_LOCK_POLL_INTERVAL_S",
    "LOCK_QUARANTINE_RETENTION_S",
    "LOCK_OWNER_FILE_NAME",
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
"""Minimum seconds to retain quarantined `.stale-<token>` tombstones before pruning."""

LOCK_OWNER_FILE_NAME = "owner.json"
"""Filename of the exclusive JSON owner record stored inside a held lock directory."""

_STAGE_REFRESH_INTERVAL_S = LOCK_QUARANTINE_RETENTION_S / 4.0
_CONTENTION_PRUNE_INTERVAL_S = 1.0
_WIN_RETRY_S = 1.0
_WIN_RETRY_POLL_S = 0.01
_MAX_OWNER_BYTES = 65_536
_SIDECAR_TOKEN_BYTES = 12  # 24 lowercase hex chars
_SIDECAR_HEX_LEN = _SIDECAR_TOKEN_BYTES * 2
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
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

_T = TypeVar("_T")
_EMPTY_NAMES: frozenset[str] = frozenset()
_is_current_process_owner = is_current_process_owner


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
    owner: dict[str, object] | None = None
    detail: str = ""

    @property
    def safe_token(self) -> str | None:
        raw = self.owner.get("token") if self.owner is not None else None
        return raw if isinstance(raw, str) and _SAFE_TOKEN_RE.fullmatch(raw) else None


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
# ---- Flat single-file directory helpers ----


def _is_symlink_or_reparse_point(st: os.stat_result) -> bool:
    """Return `True` for POSIX symlinks and Windows symlinks / NTFS junctions / reparse points."""
    return (
        stat.S_ISLNK(st.st_mode)
        or bool(getattr(st, "st_reparse_tag", 0))
        or bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)
    )


def _open_dir_nofollow(path: Path) -> int:
    return os.open(path, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC)


def _dir_handle_matches_live_path(path: Path, dir_fd: int, fst: os.stat_result) -> bool:
    try:
        if os.fstat(dir_fd).st_nlink == 0:
            return False
        live = os.lstat(path)
    except OSError:
        return False
    return (
        not _is_symlink_or_reparse_point(live)
        and stat.S_ISDIR(live.st_mode)
        and (live.st_dev, live.st_ino) == (fst.st_dev, fst.st_ino)
    )


def _retry_win_permission(op: Callable[[], _T], *, deadline: float | None = None) -> _T:
    effective_deadline = time.monotonic() + _WIN_RETRY_S if deadline is None else deadline
    while True:
        try:
            return op()
        except PermissionError:
            if sys.platform != "win32" or (remaining := effective_deadline - time.monotonic()) <= 0:
                raise
            time.sleep(min(_WIN_RETRY_POLL_S, remaining))


def _probe_fs_now(parent: Path) -> float:
    probe = parent / f".fs-clock-{secrets.token_hex(8)}"
    try:
        with probe.open("x", encoding="utf-8"):
            pass
        return os.lstat(probe).st_mtime
    except OSError:
        return time.time()
    finally:
        with contextlib.suppress(OSError):
            probe.unlink()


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
    """Refresh `lock_path`'s mtime before quarantining so `.stale-<token>` is never born expired."""
    if _PINNED_DIR_HANDLES and os.utime in os.supports_fd:
        try:
            dir_fd = _open_dir_nofollow(lock_path)
        except FileNotFoundError:
            return "absent"
        except OSError as exc:
            if exc.errno == errno.ESTALE:
                return "absent"
            if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                return "failed"
            if raise_on_error:
                raise
            return "failed"
        try:
            fst = os.fstat(dir_fd)
            if (
                fst.st_nlink == 0
                or not _dir_handle_matches_live_path(lock_path, dir_fd, fst)
                or (cur_insp.ino != 0 and (fst.st_dev, fst.st_ino) != (cur_insp.dev, cur_insp.ino))
            ):
                return "failed"
            os.utime(dir_fd, None)
            return "ok"
        except FileNotFoundError:
            return "absent"
        except OSError as exc:
            if exc.errno == errno.ESTALE:
                return "absent"
            if raise_on_error:
                raise
            return "failed"
        finally:
            os.close(dir_fd)

    try:
        st = os.lstat(lock_path)
    except FileNotFoundError:
        return "absent"
    except OSError as exc:
        if exc.errno == errno.ESTALE:
            return "absent"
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
    except OSError as exc:
        if exc.errno == errno.ESTALE:
            return "absent"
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
                    os.stat(LOCK_OWNER_FILE_NAME, dir_fd=dir_fd, follow_symlinks=False).st_mode
                ):
                    raise OSError(
                        f"refusing to remove non-regular {LOCK_OWNER_FILE_NAME!r} in {detached}"
                    )
                _retry_win_permission(
                    functools.partial(os.unlink, LOCK_OWNER_FILE_NAME, dir_fd=dir_fd)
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
        file_path = detached / LOCK_OWNER_FILE_NAME
        with contextlib.suppress(FileNotFoundError):
            fst = os.lstat(file_path)
            if _is_symlink_or_reparse_point(fst) or not stat.S_ISREG(fst.st_mode):
                raise OSError(
                    f"refusing to remove non-regular {LOCK_OWNER_FILE_NAME!r} in {detached}"
                )
            _retry_win_permission(functools.partial(os.unlink, file_path))
    with contextlib.suppress(FileNotFoundError):
        _retry_win_permission(functools.partial(os.rmdir, detached))


def _sidecar_patterns(
    lock_name: str,
) -> tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str], re.Pattern[str]]:
    esc = re.escape(lock_name)
    return (
        re.compile(rf"^\.{esc}\.stage-([0-9a-f]{{{_SIDECAR_HEX_LEN}}})$"),
        re.compile(rf"^\.{esc}\.stale-([A-Za-z0-9_-]{{1,64}})$"),
        re.compile(rf"^\.{esc}\.cleanup-([0-9a-f]{{{_SIDECAR_HEX_LEN}}})$"),
        re.compile(rf"^\.{esc}\.reclaiming-([0-9a-f]{{{_SIDECAR_HEX_LEN}}})$"),
    )


def _is_matching_sidecar_owner(
    owner: dict[str, object],
    lock_name: str,
    *,
    kind: Literal["stage", "stale", "cleanup"],
    suffix_token: str | None,
) -> bool:
    ver = owner.get("version")
    if isinstance(ver, bool) or ver != 2:
        return False
    pid = owner.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int):
        return False
    if not isinstance(owner.get("host"), str):
        return False
    tok = owner.get("token")
    if not isinstance(tok, str) or not _SAFE_TOKEN_RE.fullmatch(tok):
        return False
    rec_lock_name = owner.get("lock_name")
    if kind in {"stage", "stale"}:
        if suffix_token is None or tok != suffix_token:
            return False
        return rec_lock_name is None or rec_lock_name == lock_name
    # kind == "cleanup"
    if suffix_token is not None:
        if tok != suffix_token:
            return False
        return rec_lock_name is None or rec_lock_name == lock_name
    return rec_lock_name == lock_name


def _verify_sidecar_dir_fd(
    dir_fd: int,
    lock_name: str,
    *,
    kind: Literal["stage", "stale", "cleanup"],
    suffix_token: str | None,
) -> Literal["empty", "valid", "skip"]:
    entries = os.listdir(dir_fd)
    if not entries:
        return "empty" if kind in {"stage", "cleanup"} else "skip"
    if entries != [LOCK_OWNER_FILE_NAME]:
        return "skip"
    status, owner, _detail = _read_owner_file_fd(dir_fd)
    if status != "ok" or owner is None:
        return "skip"
    return (
        "valid"
        if _is_matching_sidecar_owner(owner, lock_name, kind=kind, suffix_token=suffix_token)
        else "skip"
    )


def _verify_sidecar_dir_win(
    dir_path: Path,
    lock_name: str,
    *,
    kind: Literal["stage", "stale", "cleanup"],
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
        return "empty" if kind in {"stage", "cleanup"} else "skip"
    if entries != [LOCK_OWNER_FILE_NAME]:
        return "skip"
    rec_path = dir_path / LOCK_OWNER_FILE_NAME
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
        owner = _parse_owner_record(raw)
        live = os.lstat(dir_path)
    except OSError:
        return "skip"
    if (
        _is_symlink_or_reparse_point(live)
        or not stat.S_ISDIR(live.st_mode)
        or (st.st_ino != 0 and (live.st_dev, live.st_ino) != (st.st_dev, st.st_ino))
    ):
        return "skip"
    if owner is None:
        return "skip"
    return (
        "valid"
        if _is_matching_sidecar_owner(owner, lock_name, kind=kind, suffix_token=suffix_token)
        else "skip"
    )


def _remove_verified_cleanup_dir(
    cleanup_path: Path, lock_name: str, *, suffix_token: str | None
) -> None:
    if _PINNED_DIR_HANDLES:
        try:
            dir_fd = _open_dir_nofollow(cleanup_path)
        except FileNotFoundError:
            return
        try:
            verdict = _verify_sidecar_dir_fd(
                dir_fd, lock_name, kind="cleanup", suffix_token=suffix_token
            )
            if verdict == "skip":
                return
            if verdict == "valid":
                with contextlib.suppress(FileNotFoundError):
                    if not stat.S_ISREG(
                        os.stat(LOCK_OWNER_FILE_NAME, dir_fd=dir_fd, follow_symlinks=False).st_mode
                    ):
                        return
                    _retry_win_permission(
                        functools.partial(os.unlink, LOCK_OWNER_FILE_NAME, dir_fd=dir_fd)
                    )
        finally:
            os.close(dir_fd)
    else:  # pragma: no cover -- Windows fallback
        verdict = _verify_sidecar_dir_win(
            cleanup_path, lock_name, kind="cleanup", suffix_token=suffix_token
        )
        if verdict == "skip":
            return
        if verdict == "valid":
            file_path = cleanup_path / LOCK_OWNER_FILE_NAME
            with contextlib.suppress(FileNotFoundError):
                fst = os.lstat(file_path)
                if _is_symlink_or_reparse_point(fst) or not stat.S_ISREG(fst.st_mode):
                    return
                _retry_win_permission(functools.partial(os.unlink, file_path))
    with contextlib.suppress(FileNotFoundError):
        _retry_win_permission(functools.partial(os.rmdir, cleanup_path))


def _prune_verified_sidecar_dir(
    lock_path: Path,
    entry_path: Path,
    *,
    kind: Literal["stage", "stale", "cleanup"],
    suffix_token: str | None,
    retention_s: float,
    now_s: float,
) -> None:
    lock_name = lock_path.name
    if _PINNED_DIR_HANDLES:
        try:
            dir_fd = _open_dir_nofollow(entry_path)
        except FileNotFoundError:
            return
        try:
            fst = os.fstat(dir_fd)
            if (now_s - fst.st_mtime) <= retention_s or not _dir_handle_matches_live_path(
                entry_path, dir_fd, fst
            ):
                return
            verdict = _verify_sidecar_dir_fd(
                dir_fd, lock_name, kind=kind, suffix_token=suffix_token
            )
        finally:
            os.close(dir_fd)
    else:  # pragma: no cover -- Windows fallback
        try:
            st = os.lstat(entry_path)
        except FileNotFoundError:
            return
        if (
            _is_symlink_or_reparse_point(st)
            or not stat.S_ISDIR(st.st_mode)
            or (now_s - st.st_mtime) <= retention_s
        ):
            return
        verdict = _verify_sidecar_dir_win(
            entry_path, lock_name, kind=kind, suffix_token=suffix_token
        )

    if verdict == "skip":
        return
    if verdict == "empty":
        with contextlib.suppress(FileNotFoundError):
            _retry_win_permission(functools.partial(os.rmdir, entry_path))
        return
    if kind == "cleanup":
        _remove_verified_cleanup_dir(entry_path, lock_name, suffix_token=None)
        return
    # Atomically detach .stage-* and .stale-* to a unique .cleanup-<24hex> BEFORE unlinking
    # owner.json so a paused waiter can never publish a partially pruned empty stage dir.
    cleanup_path = (
        lock_path.parent / f".{lock_name}.cleanup-{secrets.token_hex(_SIDECAR_TOKEN_BYTES)}"
    )
    try:
        _retry_win_permission(functools.partial(os.rename, entry_path, cleanup_path))
    except FileNotFoundError:
        return
    _remove_verified_cleanup_dir(cleanup_path, lock_name, suffix_token=suffix_token)


def _publish_reclaim_guard(
    lock_path: Path, target_token: str, *, raise_on_error: bool = False
) -> Path | None:
    """Atomically publish a regular-file hazard pointer protecting `.stale-<target_token>`."""
    tmp_path = (
        lock_path.parent / f".{lock_path.name}.cleanup-{secrets.token_hex(_SIDECAR_TOKEN_BYTES)}"
    )
    guard_path = (
        lock_path.parent / f".{lock_path.name}.reclaiming-{secrets.token_hex(_SIDECAR_TOKEN_BYTES)}"
    )
    pid = os.getpid()
    create_time, start_ticks = process_identity_times(pid)
    encoded = json.dumps(
        {
            "version": 2,
            "kind": "reclaim_guard",
            "lock_name": lock_path.name,
            "target_token": target_token,
            "host": platform.node(),
            "boot_id": local_boot_id(),
            "pidns": local_pidns(),
            "pid": pid,
            "create_time": create_time,
            "start_ticks": start_ticks,
            "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        sort_keys=True,
    ).encode("utf-8")
    fd = -1
    rename_started = False
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC
        fd = os.open(tmp_path, flags, 0o644)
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
        raise


def _unlink_reclaim_guard(guard_path: Path) -> None:
    with contextlib.suppress(FileNotFoundError, OSError):
        _retry_win_permission(functools.partial(os.unlink, guard_path))


def _read_reclaim_guard_file(
    guard_path: Path,
) -> tuple[Literal["ok", "absent", "invalid"], dict[str, object] | None]:
    raw_bytes: bytes
    if _PINNED_DIR_HANDLES:
        try:
            fd = os.open(guard_path, os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK)
        except FileNotFoundError:
            return "absent", None
        except OSError as exc:
            if exc.errno == errno.ESTALE:
                return "absent", None
            return "invalid", None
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
        except OSError as exc:
            return ("absent", None) if exc.errno == errno.ESTALE else ("invalid", None)
        finally:
            os.close(fd)
    else:  # pragma: no cover -- Windows fallback
        try:
            st = os.lstat(guard_path)
        except FileNotFoundError:
            return "absent", None
        except OSError:
            return "invalid", None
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
            return "invalid", None
        if len(raw_bytes) > _MAX_OWNER_BYTES:
            return "invalid", None

    try:
        decoded = cast(object, json.loads(raw_bytes.decode("utf-8")))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return "invalid", None
    if not isinstance(decoded, dict):
        return "invalid", None
    return "ok", {str(k): v for k, v in cast("dict[object, object]", decoded).items()}


def _is_valid_reclaim_guard(guard: dict[str, object], lock_name: str) -> bool:
    ver = guard.get("version")
    return (
        not isinstance(ver, bool)
        and ver == 2
        and guard.get("kind") == "reclaim_guard"
        and guard.get("lock_name") == lock_name
    )


def _scan_reclaim_guards(
    lock_path: Path,
    *,
    exclude_names: frozenset[str] = _EMPTY_NAMES,
    prune_dead: bool = True,
) -> tuple[bool, set[str]]:
    """
    Scan `lock_path.parent` for active `.reclaiming-<24hex>` hazard pointers.

    Returns `(block_all_stale, blocked_stale_tokens)`. Any unreadable, non-regular,
    symlink/reparse, malformed, or mismatched guard fails closed (`block_all_stale = True`)
    and is left intact. Only guards whose owner is strictly proven dead (`False`) are unlinked.
    """
    _, _, _, reclaiming_re = _sidecar_patterns(lock_path.name)
    block_all_stale = False
    blocked_tokens: set[str] = set()
    try:
        with os.scandir(lock_path.parent) as entries:
            guard_paths = [
                Path(entry.path)
                for entry in entries
                if entry.name not in exclude_names and reclaiming_re.fullmatch(entry.name)
            ]
    except OSError:
        return True, blocked_tokens

    for guard_path in guard_paths:
        status, guard = _read_reclaim_guard_file(guard_path)
        if status == "absent":
            continue
        if status != "ok" or guard is None or not _is_valid_reclaim_guard(guard, lock_path.name):
            block_all_stale = True
            continue
        alive = probe_owner_liveness(guard)
        if alive is False:
            if prune_dead:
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
) -> None:
    stage_re, stale_re, cleanup_re, reclaiming_re = _sidecar_patterns(lock_path.name)
    stage_or_cleanup: list[tuple[Path, Literal["stage", "cleanup"], str | None, float]] = []
    stale_candidates: list[tuple[Path, str, float]] = []
    cleanup_files: list[tuple[Path, float]] = []
    saw_reclaiming = False

    try:
        with os.scandir(lock_path.parent) as entries:
            for entry in entries:
                name = entry.name
                if name in exclude_names:
                    continue
                if reclaiming_re.fullmatch(name):
                    saw_reclaiming = True
                    continue
                m_stage = stage_re.fullmatch(name)
                m_stale = None if m_stage else stale_re.fullmatch(name)
                m_cleanup = None if (m_stage or m_stale) else cleanup_re.fullmatch(name)
                if not (m_stage or m_stale or m_cleanup):
                    continue
                with contextlib.suppress(OSError):
                    if entry.is_symlink():
                        continue
                    est = entry.stat(follow_symlinks=False)
                    if _is_symlink_or_reparse_point(est):
                        continue
                    if stat.S_ISDIR(est.st_mode):
                        if m_stage is not None:
                            stage_or_cleanup.append(
                                (Path(entry.path), "stage", m_stage.group(1), est.st_mtime)
                            )
                        elif m_cleanup is not None:
                            stage_or_cleanup.append(
                                (Path(entry.path), "cleanup", None, est.st_mtime)
                            )
                        elif m_stale is not None:
                            stale_candidates.append(
                                (Path(entry.path), m_stale.group(1), est.st_mtime)
                            )
                    elif m_cleanup is not None and stat.S_ISREG(est.st_mode):
                        cleanup_files.append((Path(entry.path), est.st_mtime))
    except OSError:
        log.debug("Could not scan %s for expired lock sidecars", lock_path.parent, exc_info=True)
        return

    if not stage_or_cleanup and not stale_candidates and not cleanup_files and not saw_reclaiming:
        return

    resolved_now = now_s
    if (stage_or_cleanup or stale_candidates or cleanup_files) and resolved_now is None:
        resolved_now = _probe_fs_now(lock_path.parent)

    for entry_path, kind, suffix_tok, est_mtime in stage_or_cleanup:
        assert resolved_now is not None
        if (resolved_now - est_mtime) > retention_s:
            with contextlib.suppress(OSError):
                _prune_verified_sidecar_dir(
                    lock_path,
                    entry_path,
                    kind=kind,
                    suffix_token=suffix_tok,
                    retention_s=retention_s,
                    now_s=resolved_now,
                )

    for file_path, est_mtime in cleanup_files:
        assert resolved_now is not None
        if (resolved_now - est_mtime) > retention_s:
            with contextlib.suppress(OSError):
                status, guard = _read_reclaim_guard_file(file_path)
                if (
                    status == "ok"
                    and guard is not None
                    and _is_valid_reclaim_guard(guard, lock_path.name)
                    and probe_owner_liveness(guard) is False
                ):
                    _unlink_reclaim_guard(file_path)

    expired_stale = [
        (stale_path, tok)
        for stale_path, tok, est_mtime in stale_candidates
        if resolved_now is not None and (resolved_now - est_mtime) > retention_s
    ]
    if expired_stale or saw_reclaiming:
        # Initial scan cleans up dead guards and fast-skips blocked tokens before publishing a guard.
        block_all, blocked_tokens = _scan_reclaim_guards(lock_path, prune_dead=True)
        for stale_path, tok in expired_stale:
            if block_all or tok in blocked_tokens:
                continue
            # Serialize .stale-<tok> pruning with a hazard guard so a paused concurrent pruner
            # can never detach a freshly recreated .stale-<tok> while a reclaimer holds a guard.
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
                    _prune_verified_sidecar_dir(
                        lock_path,
                        stale_path,
                        kind="stale",
                        suffix_token=tok,
                        retention_s=retention_s,
                        now_s=resolved_now,
                    )
            finally:
                _unlink_reclaim_guard(guard_path)


#
# ---- 1-syscall directory lock protocol ----


def _prepare_stage_dir(lock_path: Path, token: str) -> tuple[Path, os.stat_result]:
    stage_dir = lock_path.parent / f".{lock_path.name}.stage-{token}"
    pid = os.getpid()
    create_time, start_ticks = process_identity_times(pid)
    encoded = json.dumps(
        {
            "version": 2,
            "lock_name": lock_path.name,
            "token": token,
            "host": platform.node(),
            "boot_id": local_boot_id(),
            "pidns": local_pidns(),
            "pid": pid,
            "create_time": create_time,
            "start_ticks": start_ticks,
            "acquired_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        sort_keys=True,
    ).encode("utf-8")
    os.mkdir(stage_dir)
    fd = -1
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_CLOEXEC
        fd = os.open(stage_dir / LOCK_OWNER_FILE_NAME, flags, 0o644)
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
        with contextlib.suppress(OSError):
            _remove_flat_dir(stage_dir)
        raise


def _parse_owner_record(raw: bytes) -> dict[str, object] | None:
    try:
        decoded = cast(object, json.loads(raw.decode("utf-8")))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(decoded, dict):
        return None
    owner = {str(k): v for k, v in cast("dict[object, object]", decoded).items()}
    tok = owner.get("token")
    return owner if isinstance(tok, str) and _SAFE_TOKEN_RE.fullmatch(tok) else None


def _read_owner_file_fd(
    dir_fd: int,
) -> tuple[Literal["ok", "missing", "error"], dict[str, object] | None, str]:
    try:
        rec_fd = os.open(
            LOCK_OWNER_FILE_NAME,
            os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_NONBLOCK,
            dir_fd=dir_fd,
        )
    except FileNotFoundError:
        return "missing", None, f"lock directory is missing {LOCK_OWNER_FILE_NAME}"
    except OSError as exc:
        if exc.errno == errno.ESTALE:
            return "missing", None, f"stale file handle for {LOCK_OWNER_FILE_NAME}"
        return "error", None, f"cannot open {LOCK_OWNER_FILE_NAME}: {exc}"
    try:
        st = os.fstat(rec_fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_OWNER_BYTES:
            return "error", None, f"invalid {LOCK_OWNER_FILE_NAME}"
        raw = bytearray()
        while len(raw) <= _MAX_OWNER_BYTES and (chunk := os.read(rec_fd, 65_536)):
            raw.extend(chunk)
        if len(raw) > _MAX_OWNER_BYTES:
            return "error", None, f"{LOCK_OWNER_FILE_NAME} exceeds max size"
    except OSError as exc:
        tag: Literal["missing", "error"] = "missing" if exc.errno == errno.ESTALE else "error"
        return tag, None, f"cannot read {LOCK_OWNER_FILE_NAME}: {exc}"
    finally:
        os.close(rec_fd)
    owner = _parse_owner_record(bytes(raw))
    return (
        ("ok", owner, "")
        if owner is not None
        else ("error", None, f"invalid {LOCK_OWNER_FILE_NAME}")
    )


def _inspect_lock_path(lock_path: Path) -> _LockInspection:
    if _PINNED_DIR_HANDLES:
        try:
            dir_fd = _open_dir_nofollow(lock_path)
        except FileNotFoundError:
            return _LockInspection(kind="absent")
        except NotADirectoryError:
            return _LockInspection(kind="not_a_dir", detail="lock path is not a directory")
        except OSError as exc:
            if exc.errno == errno.ESTALE:
                return _LockInspection(kind="absent")
            if exc.errno == errno.ELOOP:
                return _LockInspection(kind="not_a_dir", detail="lock path is a symlink")
            return _LockInspection(kind="unexpected", detail=str(exc))
        try:
            fst = os.fstat(dir_fd)
            status, owner, detail = _read_owner_file_fd(dir_fd)
            if not _dir_handle_matches_live_path(lock_path, dir_fd, fst):
                return _LockInspection(kind="absent")
            if status != "ok" or owner is None:
                return _LockInspection(
                    "unexpected", fst.st_dev, fst.st_ino, fst.st_mtime, detail=detail
                )
            return _LockInspection("valid", fst.st_dev, fst.st_ino, fst.st_mtime, owner=owner)
        except FileNotFoundError:
            return _LockInspection(kind="absent")
        except OSError as exc:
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
        return _LockInspection(kind="unexpected", detail=str(exc))
    if _is_symlink_or_reparse_point(st):
        return _LockInspection(kind="not_a_dir", detail="lock path is a symlink or reparse point")
    if not stat.S_ISDIR(st.st_mode):
        return _LockInspection(kind="not_a_dir", detail="lock path is not a directory")

    def _still_same_dir() -> bool:
        try:
            live = os.lstat(lock_path)
        except OSError:
            return False
        if _is_symlink_or_reparse_point(live) or not stat.S_ISDIR(live.st_mode):
            return False
        return st.st_ino == 0 or (live.st_dev, live.st_ino) == (st.st_dev, st.st_ino)

    bad: Callable[[str], _LockInspection] = lambda m: _LockInspection(
        "unexpected", st.st_dev, st.st_ino, st.st_mtime, detail=m
    )
    rec_path = lock_path / LOCK_OWNER_FILE_NAME
    try:
        rst = os.lstat(rec_path)
        if (
            _is_symlink_or_reparse_point(rst)
            or not stat.S_ISREG(rst.st_mode)
            or rst.st_size > _MAX_OWNER_BYTES
        ):
            if not _still_same_dir():
                return _LockInspection(kind="absent")
            return bad(f"invalid {LOCK_OWNER_FILE_NAME}")
        with rec_path.open("rb") as fh:
            raw = fh.read(_MAX_OWNER_BYTES + 1)
        if len(raw) > _MAX_OWNER_BYTES:
            if not _still_same_dir():
                return _LockInspection(kind="absent")
            return bad(f"{LOCK_OWNER_FILE_NAME} exceeds max size")
        owner = _parse_owner_record(raw)
        if not _still_same_dir():
            return _LockInspection(kind="absent")
    except FileNotFoundError:
        if not _still_same_dir():
            return _LockInspection(kind="absent")
        return bad(f"lock directory is missing {LOCK_OWNER_FILE_NAME}")
    except OSError as exc:
        if not _still_same_dir():
            return _LockInspection(kind="absent")
        return bad(str(exc))
    return (
        _LockInspection("valid", st.st_dev, st.st_ino, st.st_mtime, owner=owner)
        if owner
        else bad(f"invalid {LOCK_OWNER_FILE_NAME}")
    )


def _quarantine_dead_lock(
    lock_path: Path, inspection: _LockInspection, *, deadline: float | None = None
) -> bool:
    if (token := inspection.safe_token) is None:
        return False
    guard_path = _publish_reclaim_guard(lock_path, token)
    if guard_path is None:
        return False
    tombstone = lock_path.parent / f".{lock_path.name}.stale-{token}"
    effective_deadline = time.monotonic() + _WIN_RETRY_S if deadline is None else deadline
    try:
        while True:
            cur_insp = _inspect_lock_path(lock_path)
            if cur_insp.kind == "absent":
                return True
            if cur_insp.kind != "valid" or cur_insp.safe_token != token:
                return False
            if inspection.ino != 0 and (cur_insp.dev, cur_insp.ino) != (
                inspection.dev,
                inspection.ino,
            ):
                return False
            # Refresh mtime BEFORE renaming so .stale-<token> is never visible with an
            # expired mtime (which a concurrent acquirer's sidecar pruner could delete).
            try:
                refresh = _refresh_verified_dead_dir_mtime(
                    lock_path, cur_insp, raise_on_error=(sys.platform == "win32")
                )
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


def _format_timeout_message(
    lock_path: Path, timeout: float, insp: _LockInspection, now_s: float
) -> str:
    if insp.kind in {"unexpected", "not_a_dir"}:
        detail = insp.detail or "unexpected lock path state"
    elif insp.kind == "valid" and insp.owner is not None:
        o = insp.owner
        detail = (
            f"held by pid={o.get('pid', '?')} host={o.get('host', '?')} "
            f"token={o.get('token', '?')} age={max(0.0, now_s - insp.mtime):.1f}s"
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
    stages `.<name>.stage-<token>/owner.json` (with `acquired_at` stamped at
    staging time), and publishes it to `lock_path` in one atomic `os.rename()`
    syscall, refreshing `lock_path`'s mtime on commit.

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
        NotADirectoryError: If `lock_path` is an existing symlink, NTFS
            junction/reparse point, or regular file.
        LockTimeoutError: If the lock remains contended or unexpected past `timeout`.
        OSError: On unrecoverable filesystem errors (e.g., `EACCES`, `EROFS`,
            `ENOSPC`).
    """
    path = _validate_lock_path(lock_path)
    _validate_timing(timeout, poll_interval)
    path.parent.mkdir(parents=True, exist_ok=True)
    retention_s = max(LOCK_QUARANTINE_RETENTION_S, timeout + LOCK_QUARANTINE_RETENTION_S)
    deadline = time.monotonic() + timeout
    token = secrets.token_hex(_SIDECAR_TOKEN_BYTES)
    stage_dir: Path | None
    stage_stat: os.stat_result | None
    stage_dir, stage_stat = _prepare_stage_dir(path, token)
    stage_consumed = False
    rename_attempted = False
    last_refresh_mono = time.monotonic()
    last_prune_mono: float | None = None

    def _timeout_err(insp: _LockInspection) -> LockTimeoutError:
        return LockTimeoutError(
            _format_timeout_message(path, timeout, insp, _probe_fs_now(path.parent))
        )

    def _finish(dev: int, ino: int) -> MkdirLock:
        nonlocal stage_consumed, rename_attempted
        stage_consumed = True
        lease = MkdirLock(lock_path=path, token=token, dev=dev, ino=ino)
        try:
            _touch_dir_nofollow(path)
            _prune_expired_sidecars(path, retention_s)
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
                token = secrets.token_hex(_SIDECAR_TOKEN_BYTES)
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
                insp = _inspect_lock_path(path)
                if (
                    insp.kind == "valid"
                    and insp.owner is not None
                    and insp.owner.get("token") == token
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
                rename_attempted = False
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
                rename_attempted = False
                raise
            except OSError as exc:
                rename_attempted = False
                if not isinstance(exc, FileExistsError) and exc.errno not in {
                    errno.ENOTEMPTY,
                    errno.EEXIST,
                }:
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
                and probe_owner_liveness(insp.owner) is False
            ):
                if _quarantine_dead_lock(path, insp, deadline=deadline):
                    continue
                now = time.monotonic()
                if (
                    last_prune_mono is None
                    or (now - last_prune_mono) >= _CONTENTION_PRUNE_INTERVAL_S
                ):
                    _prune_expired_sidecars(
                        path,
                        retention_s,
                        exclude_names=frozenset({stage_dir.name}),
                    )
                    last_prune_mono = now
                    if _quarantine_dead_lock(path, insp, deadline=deadline):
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
                    expected_dev=stage_stat.st_dev,
                    expected_ino=stage_stat.st_ino,
                )
        raise
    finally:
        if not stage_consumed and stage_dir is not None:
            with contextlib.suppress(OSError):
                _remove_flat_dir(stage_dir)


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
    if token is not None and (insp.owner is None or insp.owner.get("token") != token):
        return False
    return True


def _release_self_owned(
    path: Path,
    *,
    token: str | None,
    expected_dev: int | None,
    expected_ino: int | None,
    initial_insp: _LockInspection,
    effective_deadline: float,
) -> bool:
    insp = initial_insp
    bound_token = token if token is not None else initial_insp.safe_token
    bound_dev = expected_dev if expected_dev is not None else initial_insp.dev
    bound_ino = expected_ino if expected_ino is not None else initial_insp.ino
    first_attempt = True
    while True:
        if not first_attempt:
            insp = _inspect_lock_path(path)
            if not _check_release_inspection(
                path,
                insp,
                token=bound_token,
                expected_dev=bound_dev if bound_ino != 0 else expected_dev,
                expected_ino=bound_ino if bound_ino != 0 else expected_ino,
            ):
                return False
            if insp.owner is None or not _is_current_process_owner(insp.owner):
                return False
        first_attempt = False
        detached = path.parent / f".{path.name}.cleanup-{secrets.token_hex(_SIDECAR_TOKEN_BYTES)}"
        try:
            os.rename(path, detached)
        except (FileNotFoundError, FileExistsError):
            return False
        except PermissionError:
            if sys.platform != "win32" or (remaining := effective_deadline - time.monotonic()) <= 0:
                raise
            time.sleep(min(_WIN_RETRY_POLL_S, remaining))
            continue
        except OSError as exc:
            if exc.errno in {errno.ENOTEMPTY, errno.EEXIST}:
                return False
            raise
        break
    try:
        _remove_flat_dir(detached)
    except OSError:
        log.warning("Failed to remove detached lock directory %s", detached, exc_info=True)
    return True


def _release_non_self(
    path: Path,
    *,
    token: str | None,
    expected_dev: int | None,
    expected_ino: int | None,
    initial_insp: _LockInspection,
    effective_deadline: float,
) -> bool:
    suffix = (
        token
        if (token is not None and _SAFE_TOKEN_RE.fullmatch(token))
        else (initial_insp.safe_token or secrets.token_hex(_SIDECAR_TOKEN_BYTES))
    )
    bound_token = token if token is not None else initial_insp.safe_token
    bound_dev = expected_dev if expected_dev is not None else initial_insp.dev
    bound_ino = expected_ino if expected_ino is not None else initial_insp.ino
    guard_path = _publish_reclaim_guard(path, suffix, raise_on_error=True)
    assert guard_path is not None
    tombstone = path.parent / f".{path.name}.stale-{suffix}"
    try:
        while True:
            cur_insp = _inspect_lock_path(path)
            if not _check_release_inspection(
                path,
                cur_insp,
                token=bound_token,
                expected_dev=bound_dev if bound_ino != 0 else expected_dev,
                expected_ino=bound_ino if bound_ino != 0 else expected_ino,
            ):
                return False
            try:
                refresh = _refresh_verified_dead_dir_mtime(path, cur_insp, raise_on_error=True)
                if refresh != "ok":
                    return False
                os.rename(path, tombstone)
            except (FileNotFoundError, FileExistsError):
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
                if exc.errno in {errno.ENOTEMPTY, errno.EEXIST}:
                    return False
                raise
            break
        _touch_dir_nofollow(tombstone)
        # Only remove the tombstone immediately if no other active/unknown reclaim guard
        # protects this token; otherwise retain it so delayed reclaimers fail atomically.
        block_all, blocked_tokens = _scan_reclaim_guards(
            path, exclude_names=frozenset({guard_path.name}), prune_dead=False
        )
        if not block_all and suffix not in blocked_tokens:
            cleanup_path = (
                path.parent / f".{path.name}.cleanup-{secrets.token_hex(_SIDECAR_TOKEN_BYTES)}"
            )
            try:
                _retry_win_permission(functools.partial(os.rename, tombstone, cleanup_path))
                _remove_flat_dir(cleanup_path)
            except FileNotFoundError:
                pass
            except OSError:
                log.warning("Failed to remove detached lock directory %s", tombstone, exc_info=True)
        return True
    finally:
        _unlink_reclaim_guard(guard_path)


def release_mkdir_lock(
    lock_path: str | os.PathLike[str],
    *,
    token: str | None = None,
    expected_dev: int | None = None,
    expected_ino: int | None = None,
) -> bool:
    """
    Release `lock_path` via token- and inode-verified atomic rename and cleanup.

    When `lock_path` is strictly proven to belong to the current live process,
    self-release renames directly to `.<name>.cleanup-<id>` and removes it
    immediately without creating a `.stale-*` tombstone or `.reclaiming-*` guard.
    Non-self releases publish a `.reclaiming-<id>` hazard pointer, re-verify
    ownership, quarantine into `.<name>.stale-<token>`, and remove the tombstone
    immediately when no other reclaim guard protects that token.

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
        NotADirectoryError: If `lock_path` is a symlink, reparse point, or non-directory.
        OSError: If `lock_path` is unreadable or a same-inode directory with
            missing/corrupt `owner.json`.
    """
    path = _validate_lock_path(lock_path)
    with _serialize_in_process_release(path):
        effective_deadline = time.monotonic() + _WIN_RETRY_S
        insp = _inspect_lock_path(path)
        if not _check_release_inspection(
            path,
            insp,
            token=token,
            expected_dev=expected_dev,
            expected_ino=expected_ino,
        ):
            return False
        if insp.owner is not None and _is_current_process_owner(insp.owner):
            return _release_self_owned(
                path,
                token=token,
                expected_dev=expected_dev,
                expected_ino=expected_ino,
                initial_insp=insp,
                effective_deadline=effective_deadline,
            )
        return _release_non_self(
            path,
            token=token,
            expected_dev=expected_dev,
            expected_ino=expected_ino,
            initial_insp=insp,
            effective_deadline=effective_deadline,
        )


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
        NotADirectoryError: If `lock_path` is an existing symlink, NTFS
            junction/reparse point, or regular file.
        LockTimeoutError: If acquisition times out.
        OSError: On unrecoverable filesystem errors during acquisition.
            `OSError` during teardown release is logged at debug level and
            suppressed so exceptions from the body are not masked.
    """
    lease = acquire_mkdir_lock(
        lock_path, timeout=timeout, poll_interval=poll_interval, reclaim_dead=reclaim_dead
    )
    try:
        yield
    finally:
        try:
            lease.release()
        except OSError:
            log.debug("Could not release lock %s", lock_path, exc_info=True)
