"""Tests for zero-dependency `mkdir_lock` directory mutex and stdlib liveness."""

from __future__ import annotations

import ast
import ctypes
import errno
import importlib
import json
import os
import platform
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, final

import pytest

import strif
from strif import (
    DEFAULT_LOCK_POLL_INTERVAL_S,
    DEFAULT_LOCK_TIMEOUT_S,
    LOCK_OWNER_FILE_NAME,
    LockTimeoutError,
    MkdirLock,
    acquire_mkdir_lock,
    mkdir_lock,
    release_mkdir_lock,
)
from strif import _liveness as lv
from strif.mkdir_lock import (
    LOCK_QUARANTINE_RETENTION_S,
    _LockInspection,  # pyright: ignore[reportPrivateUsage]
)

ml: Any = importlib.import_module("strif.mkdir_lock")


def _write_owner_record(lock_path: Path, payload: dict[str, object]) -> None:
    lock_path.mkdir(parents=True, exist_ok=True)
    (lock_path / LOCK_OWNER_FILE_NAME).write_text(json.dumps(payload), encoding="utf-8")


def _dead_owner_record(token: str) -> dict[str, object]:
    return {
        "version": 2,
        "token": token,
        "host": platform.node(),
        "boot_id": lv.local_boot_id(),
        "pidns": lv.local_pidns(),
        "pid": 2147483647,
        "create_time": 1.0,
    }


def _subproc_env() -> dict[str, str]:
    env = os.environ.copy()
    assert strif.__file__ is not None
    src_dir = str(Path(strif.__file__).resolve().parent.parent)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing}" if existing else src_dir
    return env


def test_mkdir_lock_is_zero_dependency_stdlib_only() -> None:
    """mkdir_lock.py and _liveness.py import only Python stdlib (plus relative ._liveness)."""
    targets: tuple[tuple[ModuleType, set[str]], ...] = ((lv, set()), (ml, {"_liveness"}))
    for mod, allow_rel in targets:
        assert mod.__file__ is not None
        source_path = Path(mod.__file__)
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(source_path))

        imported_roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_roots.add(alias.name.split(".", 1)[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    assert node.level == 1 and node.module in allow_rel, (
                        f"unexpected relative import in {source_path.name}: {node.module}"
                    )
                    continue
                assert node.module is not None
                imported_roots.add(node.module.split(".", 1)[0])

        non_stdlib = imported_roots - sys.stdlib_module_names
        assert not non_stdlib, (
            f"non-stdlib imports found in {source_path.name}: {sorted(non_stdlib)}"
        )

        lower = source.lower()
        for forbidden in ("metaproc", "psutil"):
            assert forbidden not in lower, f"extraneous reference {forbidden!r} in {source_path}"

    top_level_exports = (
        "DEFAULT_LOCK_TIMEOUT_S",
        "DEFAULT_LOCK_POLL_INTERVAL_S",
        "LOCK_OWNER_FILE_NAME",
        "LockTimeoutError",
        "MkdirLock",
        "acquire_mkdir_lock",
        "release_mkdir_lock",
        "mkdir_lock",
    )
    for name in top_level_exports:
        assert name in ml.__all__
        assert name in strif.__all__
        assert hasattr(strif, name)
        assert getattr(strif, name) is getattr(ml, name)

    # LOCK_QUARANTINE_RETENTION_S is exported on strif.mkdir_lock, not cluttering top-level strif.
    assert "LOCK_QUARANTINE_RETENTION_S" in ml.__all__
    assert "LOCK_QUARANTINE_RETENTION_S" not in strif.__all__
    assert not hasattr(strif, "local_file_lock")

    assert DEFAULT_LOCK_TIMEOUT_S > 0
    assert DEFAULT_LOCK_POLL_INTERVAL_S > 0
    assert LOCK_QUARANTINE_RETENTION_S > 0
    assert LOCK_OWNER_FILE_NAME == "owner.json"
    assert issubclass(LockTimeoutError, RuntimeError)
    assert not issubclass(LockTimeoutError, OSError)


def test_context_manager_releases_lock_and_leaves_parent_clean(tmp_path: Path) -> None:
    lock_path = tmp_path / "nested" / "resource.lock"

    # Supports str, Path, and custom os.PathLike[str], auto-creating missing parent dirs.
    @final
    class _PathWrapper:
        def __init__(self, inner: Path) -> None:
            self._inner = inner

        def __fspath__(self) -> str:
            return str(self._inner)

    with mkdir_lock(str(lock_path)):
        assert lock_path.is_dir()
        assert (lock_path / LOCK_OWNER_FILE_NAME).is_file()
        rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["version"] == 2
        assert rec["pid"] == os.getpid()
        assert rec["boot_id"] == lv.local_boot_id()
        assert isinstance(rec["create_time"], float)

    assert not lock_path.exists()
    assert list(lock_path.parent.iterdir()) == []

    with mkdir_lock(_PathWrapper(lock_path)):
        assert lock_path.is_dir()
    assert not lock_path.exists()


def test_split_lease_release_unlocks_path(tmp_path: Path) -> None:
    lock_path = tmp_path / "resource.lock"

    lease = acquire_mkdir_lock(lock_path)
    assert isinstance(lease, MkdirLock)
    assert lock_path.is_dir()
    assert lease.token is not None
    assert lease.release() is True
    assert lease.release() is False
    assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []


def test_split_lease_times_out_with_rich_holder_diagnostics(tmp_path: Path) -> None:
    lock_path = tmp_path / "resource.lock"

    with mkdir_lock(lock_path), pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.05, poll_interval=0.01)

    msg = str(exc_info.value)
    assert "0.05s" in msg
    assert f"pid={os.getpid()}" in msg
    assert f"host={platform.node()}" in msg
    assert "token=" in msg
    assert "age=" in msg
    assert "inspect the lock directory" in msg


def test_two_waiters_dead_reclaim_aba_never_admits_two_holders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two waiters racing on a dead lock's .stale-<token> cannot evict the winner's successor."""
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record("dead-token-0001"))

    w2_paused = threading.Event()
    w1_acquired = threading.Event()
    w2_finished = threading.Event()
    acquired: list[MkdirLock] = []
    errors: list[Exception] = []
    results_lock = threading.Lock()
    real_quarantine = ml._quarantine_dead_lock  # pyright: ignore[reportPrivateUsage]
    call_count = 0

    def gated_quarantine(
        path: Path,
        inspection: _LockInspection,
        *,
        deadline: float | None = None,
    ) -> bool:
        nonlocal call_count
        with results_lock:
            call_count += 1
            num = call_count
        if num == 1:
            w2_paused.set()
            assert w1_acquired.wait(timeout=5.0)
        return real_quarantine(path, inspection, deadline=deadline)

    monkeypatch.setattr(ml, "_quarantine_dead_lock", gated_quarantine)

    def waiter2() -> None:
        try:
            lease = acquire_mkdir_lock(lock_path, timeout=0.15, poll_interval=0.01)
            with results_lock:
                acquired.append(lease)
        except LockTimeoutError as exc:
            with results_lock:
                errors.append(exc)
        finally:
            w2_finished.set()

    t2 = threading.Thread(target=waiter2)
    t2.start()
    assert w2_paused.wait(timeout=5.0)

    w1 = acquire_mkdir_lock(lock_path, timeout=0.5, poll_interval=0.01)
    with results_lock:
        acquired.append(w1)
    w1_acquired.set()
    t2.join(timeout=5.0)
    assert not t2.is_alive()
    assert w2_finished.is_set()

    try:
        assert len(acquired) == 1, f"expected 1 holder, got {len(acquired)}"
        assert len(errors) == 1
        assert lock_path.is_dir()
        rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == w1.token
        tombstone = tmp_path / ".resource.lock.stale-dead-token-0001"
        assert (tombstone / LOCK_OWNER_FILE_NAME).is_file()
    finally:
        for lease in acquired:
            lease.release()


def test_expired_dead_lock_quarantine_refreshes_mtime_before_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B1 regression: dead lock >300s old gets mtime refreshed BEFORE rename so pruner cannot drop tombstone."""
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record("dead-old-tok"))
    old = time.time() - (LOCK_QUARANTINE_RETENTION_S + 300.0)
    os.utime(lock_path, (old, old))

    tombstone = tmp_path / ".resource.lock.stale-dead-old-tok"
    real_rename = os.rename
    real_touch = ml._touch_dir_nofollow  # pyright: ignore[reportPrivateUsage]

    c_ready = threading.Event()
    a_paused = threading.Event()
    b_done = threading.Event()
    c_done = threading.Event()
    holders: list[tuple[str, MkdirLock]] = []
    c_errors: list[Exception] = []
    guard = threading.Lock()
    c_tid: list[int | None] = [None]
    a_tid: list[int | None] = [None]

    def hooked_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(src) == lock_path and Path(dst) == tombstone:
            if threading.get_ident() == c_tid[0]:
                c_ready.set()
                assert b_done.wait(timeout=5.0)
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def hooked_touch(path: Path) -> bool:
        if path == tombstone and threading.get_ident() == a_tid[0]:
            a_paused.set()
            assert c_done.wait(timeout=5.0)
        return real_touch(path)

    def run_c() -> None:
        c_tid[0] = threading.get_ident()
        try:
            lease_c = acquire_mkdir_lock(lock_path, timeout=0.15, poll_interval=0.01)
            with guard:
                holders.append(("C", lease_c))
        except LockTimeoutError as exc:
            with guard:
                c_errors.append(exc)
        finally:
            c_done.set()

    def run_a() -> None:
        a_tid[0] = threading.get_ident()
        try:
            lease_a = acquire_mkdir_lock(lock_path, timeout=0.05, poll_interval=0.01)
            with guard:
                holders.append(("A", lease_a))
        except LockTimeoutError:
            pass

    monkeypatch.setattr("os.rename", hooked_rename)
    monkeypatch.setattr(ml, "_touch_dir_nofollow", hooked_touch)

    tc = threading.Thread(target=run_c)
    tc.start()
    assert c_ready.wait(timeout=5.0)

    ta = threading.Thread(target=run_a)
    ta.start()
    assert a_paused.wait(timeout=5.0)

    lease_b = acquire_mkdir_lock(lock_path, timeout=1.0, poll_interval=0.01)
    with guard:
        holders.append(("B", lease_b))
    try:
        # Tombstone mtime was refreshed BEFORE rename, so B's post-acquire prune retained it.
        assert (tombstone / LOCK_OWNER_FILE_NAME).is_file()
        b_done.set()
        tc.join(timeout=5.0)
        ta.join(timeout=5.0)
        assert not tc.is_alive()
        assert not ta.is_alive()

        assert len(holders) == 1 and holders[0][0] == "B"
        assert len(c_errors) == 1
        rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == lease_b.token
    finally:
        b_done.set()
        c_done.set()
        monkeypatch.setattr("os.rename", real_rename)
        monkeypatch.setattr(ml, "_touch_dir_nofollow", real_touch)
        for _, lease in holders:
            lease.release()


def test_direct_rename_aba_tombstone_blocks_second_reclaimer(tmp_path: Path) -> None:
    """Even bypassing lstat, non-empty .stale-<token> blocks a stalled waiter's os.rename."""
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record("dead-aba-tok"))
    snap1 = ml._inspect_lock_path(lock_path)  # pyright: ignore[reportPrivateUsage]
    snap2 = ml._inspect_lock_path(lock_path)  # pyright: ignore[reportPrivateUsage]
    assert snap1.kind == "valid"

    assert ml._quarantine_dead_lock(lock_path, snap1) is True  # pyright: ignore[reportPrivateUsage]
    w1 = acquire_mkdir_lock(lock_path, timeout=0.1)
    try:
        assert (
            ml._quarantine_dead_lock(lock_path, snap2) is False  # pyright: ignore[reportPrivateUsage]
        )
        tombstone = tmp_path / ".resource.lock.stale-dead-aba-tok"
        with pytest.raises(OSError):
            os.rename(lock_path, tombstone)
        rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == w1.token
    finally:
        assert w1.release() is True


def test_evicted_holder_late_release_cannot_delete_successor_lock(tmp_path: Path) -> None:
    """Displaced holder releasing after replacement must not delete the successor's lock."""
    lock_path = tmp_path / "resource.lock"

    holder1 = acquire_mkdir_lock(lock_path, timeout=0.1)
    assert release_mkdir_lock(lock_path) is True
    holder2 = acquire_mkdir_lock(lock_path, timeout=0.1)

    try:
        assert holder1.release() is False
        assert lock_path.is_dir(), "displaced holder deleted successor's lock directory"

        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
    finally:
        assert holder2.release() is True


def test_symlink_non_dir_and_foreign_dir_refused_fail_closed(tmp_path: Path) -> None:
    """Symlinks and regular files fail loud immediately; non-empty foreign dirs fail closed."""
    target = tmp_path / "target_dir"
    target.mkdir()
    sentinel = target / "keep.txt"
    sentinel.write_text("precious", encoding="utf-8")

    symlink_lock = tmp_path / "resource.lock"
    symlink_lock.symlink_to(target, target_is_directory=True)

    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(symlink_lock, timeout=0.2, poll_interval=0.02)
    assert symlink_lock.is_symlink()
    assert sentinel.read_text(encoding="utf-8") == "precious"
    assert not any(p.name.startswith(".resource.lock.stage-") for p in tmp_path.iterdir())

    with pytest.raises(OSError, match="symlink"):
        release_mkdir_lock(symlink_lock)
    assert sentinel.read_text(encoding="utf-8") == "precious"

    regular = tmp_path / "file.lock"
    regular.write_text("not a dir", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(regular, timeout=0.2, poll_interval=0.01)
    assert regular.read_text(encoding="utf-8") == "not a dir"
    with pytest.raises(OSError, match="not a directory"):
        release_mkdir_lock(regular)

    nested_lock = tmp_path / "nested.lock"
    (nested_lock / "foreign_subdir").mkdir(parents=True)
    keep = nested_lock / "foreign_subdir" / "data.txt"
    keep.write_text("intact", encoding="utf-8")
    with pytest.raises(LockTimeoutError, match=LOCK_OWNER_FILE_NAME):
        acquire_mkdir_lock(nested_lock, timeout=0.04, poll_interval=0.01)
    assert keep.read_text(encoding="utf-8") == "intact"
    with pytest.raises(OSError, match=LOCK_OWNER_FILE_NAME):
        release_mkdir_lock(nested_lock)


def test_windows_file_exists_and_permission_error_raise_not_a_dir_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A1 regression: Windows FileExistsError/PermissionError on file or symlink raises NotADirectoryError immediately."""
    regular = tmp_path / "file.lock"
    regular.write_text("not a dir", encoding="utf-8")
    target = tmp_path / "real_dir"
    target.mkdir()
    sym = tmp_path / "sym.lock"
    sym.symlink_to(target, target_is_directory=True)
    real_rename = os.rename

    def win_file_exists_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        dp = Path(dst)
        if dp.exists() or dp.is_symlink():
            raise FileExistsError(errno.EEXIST, "ERROR_ALREADY_EXISTS", str(src), 183, str(dst))
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(ml, "_PINNED_DIR_HANDLES", False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.rename", win_file_exists_rename)

    for bad_target in (regular, sym):
        t0 = time.monotonic()
        with pytest.raises(NotADirectoryError):
            acquire_mkdir_lock(bad_target, timeout=5.0, poll_interval=0.05)
        assert (time.monotonic() - t0) < 1.0, "spun instead of raising NotADirectoryError"

    # Also verify exhausted PermissionError against a non-directory raises NotADirectoryError.
    def win_perm_denied(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst) == regular:
            raise PermissionError("simulated WinError 5 on non-dir target")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", win_perm_denied)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(regular, timeout=0.02, poll_interval=0.005)


def test_windows_ntfs_junction_reparse_point_refused_everywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B2 regression: Windows NTFS directory junction (S_IFDIR + REPARSE_POINT) is never traversed or unlinked."""
    target = tmp_path / "victim_target"
    target.mkdir()
    victim_owner = target / LOCK_OWNER_FILE_NAME
    victim_owner.write_text(json.dumps(_dead_owner_record("victim-tok")), encoding="utf-8")

    junction_sidecar = tmp_path / ".res.lock.stale-junc"
    junction_sidecar.symlink_to(target, target_is_directory=True)
    junction_lock = tmp_path / "res.lock"
    junction_lock.symlink_to(target, target_is_directory=True)

    real_lstat = os.lstat
    real_scandir = os.scandir
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

    def _make_junction_stat(st: os.stat_result) -> Any:
        return SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o755,
            st_dev=st.st_dev,
            st_ino=st.st_ino,
            st_mtime=time.time() - 10_000.0,
            st_size=0,
            st_file_attributes=reparse_flag,
            st_reparse_tag=0xA0000003,
        )

    def win_junction_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> Any:
        st = real_lstat(path, dir_fd=dir_fd)
        if Path(path) in {junction_sidecar, junction_lock}:
            return _make_junction_stat(st)
        return st

    @final
    class _FakeJunctionEntry:
        def __init__(self, real_entry: os.DirEntry[str]) -> None:
            self._real = real_entry
            self.name = real_entry.name
            self.path = real_entry.path

        def is_symlink(self) -> bool:
            # Windows NTFS junctions report is_symlink() == False!
            return False if Path(self.path) == junction_sidecar else self._real.is_symlink()

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            if Path(self.path) == junction_sidecar:
                return True
            return self._real.is_dir(follow_symlinks=follow_symlinks)

        def stat(self, *, follow_symlinks: bool = True) -> Any:
            st = self._real.stat(follow_symlinks=follow_symlinks)
            if Path(self.path) == junction_sidecar:
                return _make_junction_stat(st)
            return st

    @final
    class _FakeScandirCtx:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def __enter__(self) -> list[_FakeJunctionEntry]:
            return [_FakeJunctionEntry(e) for e in self._inner.__enter__()]

        def __exit__(self, *args: object) -> Any:
            return self._inner.__exit__(*args)

    def fake_scandir(path: os.PathLike[str] | str = ".") -> Any:
        return _FakeScandirCtx(real_scandir(path))

    monkeypatch.setattr(ml, "_PINNED_DIR_HANDLES", False)
    monkeypatch.setattr("os.lstat", win_junction_lstat)
    monkeypatch.setattr("os.scandir", fake_scandir)

    # 1. _remove_flat_dir refuses the junction and leaves victim_target/owner.json intact.
    with pytest.raises(NotADirectoryError):
        ml._remove_flat_dir(junction_sidecar)  # pyright: ignore[reportPrivateUsage]
    assert victim_owner.is_file()

    # 2. _prune_expired_sidecars skips the expired junction sidecar and never unlinks target.
    ml._prune_expired_sidecars(  # pyright: ignore[reportPrivateUsage]
        junction_lock, LOCK_QUARANTINE_RETENTION_S, now_s=time.time()
    )
    assert victim_owner.is_file()

    # 3. _inspect_lock_path reports not_a_dir, _touch_dir_nofollow returns False, release raises NotADirectoryError.
    assert ml._inspect_lock_path(junction_lock).kind == "not_a_dir"  # pyright: ignore[reportPrivateUsage]
    assert ml._touch_dir_nofollow(junction_lock) is False  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(NotADirectoryError):
        release_mkdir_lock(junction_lock)
    assert victim_owner.is_file()


def test_malformed_owner_json_huge_ints_and_deep_nesting_fail_closed(tmp_path: Path) -> None:
    """B4 regression: huge JSON ints (10**400 / 5000 digits) and deep nesting fail closed."""
    # 1. create_time = 10**400 triggers OverflowError in float() unless suppressed.
    overflow_rec = _dead_owner_record("overflow-tok")
    overflow_rec["create_time"] = 10**400
    assert lv.probe_owner_liveness(overflow_rec) is False  # dead PID still evaluated with ct=None

    overflow_lock = tmp_path / "overflow.lock"
    live_overflow_rec: dict[str, object] = {
        "version": 2,
        "token": "live-overflow-tok",
        "host": platform.node(),
        "boot_id": lv.local_boot_id(),
        "pidns": lv.local_pidns(),
        "pid": os.getpid(),
        "create_time": 10**400,
    }
    _write_owner_record(overflow_lock, live_overflow_rec)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(overflow_lock, timeout=0.0)
    assert release_mkdir_lock(overflow_lock) is True

    # 2. 5000-digit integer JSON triggers ValueError (int_max_str_digits) in json.loads.
    bigint_bytes = b'{"token":"bigint-tok","x":' + (b"9" * 5000) + b"}"
    assert ml._parse_owner_record(bigint_bytes) is None  # pyright: ignore[reportPrivateUsage]
    bigint_lock = tmp_path / "bigint.lock"
    bigint_lock.mkdir()
    (bigint_lock / LOCK_OWNER_FILE_NAME).write_bytes(bigint_bytes)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(bigint_lock, timeout=0.0)

    # 3. Deeply nested JSON triggers RecursionError unless caught.
    nested_bytes = (b"[" * 5000) + (b"]" * 5000)
    assert ml._parse_owner_record(nested_bytes) is None  # pyright: ignore[reportPrivateUsage]


def test_prepare_stage_dir_nfs_close_error_no_double_close_no_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B5 regression: NFS close() ENOSPC is not double-closed, not masked by EBADF, and cleans stage_dir."""
    lock_path = tmp_path / "nfs.lock"
    real_open = os.open
    real_close = os.close
    open_fds: set[int] = set()
    double_closed: list[int] = []
    failed_once = False

    def track_open(
        path: os.PathLike[str] | str,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        opened = real_open(path, flags, mode, dir_fd=dir_fd)
        open_fds.add(opened)
        return opened

    def nfs_close_enospc(fd: int) -> None:
        nonlocal failed_once
        if fd not in open_fds:
            double_closed.append(fd)
        open_fds.discard(fd)
        if not failed_once:
            failed_once = True
            real_close(fd)  # kernel closed fd even though close() returned ENOSPC
            raise OSError(errno.ENOSPC, "No space left on device")
        real_close(fd)

    monkeypatch.setattr("os.open", track_open)
    monkeypatch.setattr("os.close", nfs_close_enospc)
    with pytest.raises(OSError) as exc_info:
        ml._prepare_stage_dir(lock_path, "enospc-tok")  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr("os.close", real_close)
    monkeypatch.setattr("os.open", real_open)

    assert exc_info.value.errno == errno.ENOSPC
    assert not double_closed, f"fd was double-closed: {double_closed}"
    assert not open_fds, f"fd leaked: {open_fds}"
    assert not list(tmp_path.glob(".nfs.lock.stage-*")), "stage_dir leaked after close() failure"


def test_windows_inspect_transient_oserror_race_and_owner_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B6 regression: Windows fallback re-lstats on OSError and caps owner.json reads."""
    lock_path = tmp_path / "winrace.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    real_open: Callable[..., Any] = Path.open
    injected = False

    def race_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        nonlocal injected
        if self == lock_path / LOCK_OWNER_FILE_NAME and not injected:
            injected = True
            assert h1.release() is True
            raise PermissionError(errno.EACCES, "simulated WinError 32 during concurrent rename")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(ml, "_PINNED_DIR_HANDLES", False)
    monkeypatch.setattr(Path, "open", race_open)
    insp = ml._inspect_lock_path(lock_path)  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(Path, "open", real_open)
    assert not lock_path.exists()
    assert insp.kind == "absent"

    # Hard byte cap: even if lstat reports small st_size before file grows, read is bounded.
    oversized_lock = tmp_path / "oversized.lock"
    oversized_lock.mkdir()
    owner_file = oversized_lock / LOCK_OWNER_FILE_NAME
    owner_file.write_bytes(b"{" + (b" " * (ml._MAX_OWNER_BYTES + 128)) + b"}")  # pyright: ignore[reportPrivateUsage]
    real_lstat = os.lstat

    def spoof_small_size(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> Any:
        st = real_lstat(path, dir_fd=dir_fd)
        if Path(path) == owner_file:
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_dev=st.st_dev,
                st_ino=st.st_ino,
                st_mtime=st.st_mtime,
                st_size=10,
            )
        return st

    monkeypatch.setattr("os.lstat", spoof_small_size)
    oversized_insp = ml._inspect_lock_path(oversized_lock)  # pyright: ignore[reportPrivateUsage]
    assert oversized_insp.kind == "unexpected"
    assert "exceeds max size" in oversized_insp.detail


def test_reclaim_dead_policy_and_live_host_stdlib_liveness(tmp_path: Path) -> None:
    """Verify real stdlib process liveness (self, exited child, zombie, recycled, EPERM, scope)."""
    lock_path = tmp_path / "scoped.lock"
    my_create_time, _ = lv.process_identity_times(os.getpid())
    assert my_create_time is not None
    assert lv.local_boot_id() is not None
    assert lv.probe_local_pid(os.getpid(), expected_create_time=my_create_time) is True

    # 1. Dead same-scope PID with reclaim_dead=False -> NEVER reclaimed.
    _write_owner_record(lock_path, _dead_owner_record("dead-no-reclaim"))
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0, reclaim_dead=False)
    assert lock_path.is_dir()

    # 2. Same dead local PID with reclaim_dead=True (default) -> reclaimed immediately.
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True

    # 3. Live subprocess -> NOT reclaimed; once exited (even while zombie/unreaped) -> reclaimed.
    child = subprocess.Popen(
        [sys.executable, "-c", "import sys; print('ready', flush=True); sys.stdin.read()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert child.stdout is not None and child.stdin is not None
    assert child.stdout.readline().strip() == "ready"
    child_ct, child_ticks = lv.process_identity_times(child.pid)
    assert (
        lv.probe_local_pid(
            child.pid, expected_create_time=child_ct, expected_start_ticks=child_ticks
        )
        is True
    )
    # Signal child to exit WITHOUT reaping it yet (zombie state on POSIX / exited handle on Windows).
    child.stdin.close()
    deadline = time.monotonic() + 5.0
    while (
        lv.probe_local_pid(
            child.pid, expected_create_time=child_ct, expected_start_ticks=child_ticks
        )
        is True
    ):
        assert time.monotonic() < deadline, "child did not exit in time"
        time.sleep(0.01)
    assert (
        lv.probe_local_pid(
            child.pid, expected_create_time=child_ct, expected_start_ticks=child_ticks
        )
        is False
    )
    _write_owner_record(
        lock_path,
        {
            "version": 2,
            "token": "exited-child-tok",
            "host": platform.node(),
            "boot_id": lv.local_boot_id(),
            "pidns": lv.local_pidns(),
            "pid": child.pid,
            "create_time": child_ct,
            "start_ticks": child_ticks,
        },
    )
    try:
        lease = acquire_mkdir_lock(lock_path, timeout=0.0)
        assert lease.release() is True
    finally:
        child.stdout.close()
        child.wait(timeout=5.0)
    assert (
        lv.probe_local_pid(
            child.pid, expected_create_time=child_ct, expected_start_ticks=child_ticks
        )
        is False
    )

    # 4. Live same-scope PID -> NEVER evicted by age even if backdated hours.
    _write_owner_record(
        lock_path,
        {
            "version": 2,
            "token": "live-local-1",
            "host": platform.node(),
            "boot_id": lv.local_boot_id(),
            "pidns": lv.local_pidns(),
            "pid": os.getpid(),
            "create_time": my_create_time,
        },
    )
    old = time.time() - 7200
    os.utime(lock_path, (old, old))
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert release_mkdir_lock(lock_path) is True

    # 5. Recycled PID (live PID with mismatched create_time) -> proven dead -> reclaimed.
    _write_owner_record(
        lock_path,
        {
            "version": 2,
            "token": "recycled-pid-1",
            "host": platform.node(),
            "boot_id": lv.local_boot_id(),
            "pidns": lv.local_pidns(),
            "pid": os.getpid(),
            "create_time": my_create_time - 30.0,
        },
    )
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True

    # 6. Other-user live PID (PID 1 on POSIX, EPERM) -> fail-closed alive (True).
    if sys.platform in {"darwin", "linux"}:
        assert lv.probe_local_pid(1) is True

    # 7. Mismatched host, boot_id, or pidns -> unknown (fail closed).
    for label, overrides in [
        ("remote-host", {"host": "other-host.example"}),
        ("other-boot", {"boot_id": "different-boot-uuid"}),
        ("other-pidns", {"pidns": "pid:[9999999999]"}),
    ]:
        record = _dead_owner_record(f"scope-{label}")
        record.update(overrides)
        _write_owner_record(lock_path, record)
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert release_mkdir_lock(lock_path) is True


def test_stdlib_liveness_edge_cases_and_linux_proc_stat_parser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validate malformed/out-of-range PIDs, Linux /proc/pid/stat parsing, unsupported OS, boot_id."""
    bad_pids: tuple[object, ...] = (
        True,
        False,
        0,
        -10,
        "1234",
        1234.0,
        {},
        (1 << 32) + os.getpid(),
    )
    for bad_pid in bad_pids:
        assert lv.probe_local_pid(bad_pid) is None
        bad_owner = _dead_owner_record("bad-pid")
        bad_owner["pid"] = bad_pid
        assert lv.probe_owner_liveness(bad_owner) is None

    # Linux /proc/<pid>/stat parser handles spaces and nested parentheses inside (comm).
    tricky_stat = "1234 (my (weird) proc) S " + " ".join(["0"] * 18) + " 500 0 0"
    assert lv.parse_linux_proc_stat(tricky_stat, clk_tck=100, boot_time_s=1000) == (
        True,
        1005.0,
        500,
    )
    zombie_stat = "1234 (defunct (1)) Z " + " ".join(["0"] * 18) + " 500 0 0"
    assert lv.parse_linux_proc_stat(zombie_stat, clk_tck=100, boot_time_s=1000) == (
        False,
        None,
        None,
    )

    # Unsupported OS fails closed (returns None, never False).
    monkeypatch.setattr(sys, "platform", "plan9")
    assert lv.probe_local_pid(os.getpid()) is None
    monkeypatch.undo()

    # Boot ID comparison: +-5s tolerance for boot:<int>, exact equality for UUIDs.
    assert lv.boot_ids_match("boot:1700000000", "boot:1700000001") is True
    assert lv.boot_ids_match("boot:1700000000", "boot:1700000005") is True
    assert lv.boot_ids_match("boot:1700000000", "boot:1700000006") is False
    assert (
        lv.boot_ids_match(
            "11111111-2222-3333-4444-555555555555", "11111111-2222-3333-4444-555555555555"
        )
        is True
    )
    assert (
        lv.boot_ids_match(
            "11111111-2222-3333-4444-555555555555", "aaaaaaaa-2222-3333-4444-555555555555"
        )
        is False
    )
    assert lv.boot_ids_match("boot:1700000000", "11111111-2222-3333-4444-555555555555") is False

    # Missing boot_id or Linux pidns fails closed instead of probing local PIDs.
    lock_path = tmp_path / "strict.lock"
    _write_owner_record(
        lock_path,
        {
            "version": 2,
            "token": "missing-pidns",
            "host": platform.node(),
            "boot_id": lv.local_boot_id(),
            "pidns": None,
            "pid": 2147483647,
            "create_time": 100.0,
        },
    )
    monkeypatch.setattr(lv, "local_pidns", lambda: "pid:[4026531836]")
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert release_mkdir_lock(lock_path) is True

    _write_owner_record(
        lock_path,
        {
            "version": 2,
            "token": "missing-boot",
            "host": platform.node(),
            "boot_id": None,
            "pidns": "pid:[4026531836]",
            "pid": 2147483647,
            "create_time": 100.0,
        },
    )
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert release_mkdir_lock(lock_path) is True


def test_quarantine_retention_and_scaled_flat_sidecar_pruning(tmp_path: Path) -> None:
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record("deadtok1"))
    old = time.time() - 3600
    os.utime(lock_path, (old, old))

    expired_stale = tmp_path / ".resource.lock.stale-expiredtok"
    _write_owner_record(expired_stale, _dead_owner_record("expiredtok"))
    stage_tok = "a1b2c3d4e5f60123456789ab"
    expired_stage = tmp_path / f".resource.lock.stage-{stage_tok}"
    stage_rec = _dead_owner_record(stage_tok)
    stage_rec["lock_name"] = "resource.lock"
    _write_owner_record(expired_stage, stage_rec)
    cleanup_id = "0123456789abcdef01234567"
    expired_cleanup = tmp_path / f".resource.lock.cleanup-{cleanup_id}"
    cleanup_rec = _dead_owner_record("cleanuptok")
    cleanup_rec["lock_name"] = "resource.lock"
    _write_owner_record(expired_cleanup, cleanup_rec)
    unrelated_rel = tmp_path / ".resource.lock.rel-oldrel"
    _write_owner_record(unrelated_rel, _dead_owner_record("oldrel"))
    expired_mtime = time.time() - (LOCK_QUARANTINE_RETENTION_S + 60)
    for sidecar in (expired_stale, expired_stage, expired_cleanup, unrelated_rel):
        os.utime(sidecar, (expired_mtime, expired_mtime))

    external_target = tmp_path / "external_target"
    external_target.mkdir()
    (external_target / "keep.txt").write_text("safe", encoding="utf-8")
    symlink_tombstone = tmp_path / ".resource.lock.stale-symlinked"
    symlink_tombstone.symlink_to(external_target, target_is_directory=True)

    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        fresh_tombstone = tmp_path / ".resource.lock.stale-deadtok1"
        assert fresh_tombstone.is_dir()
        assert (fresh_tombstone / LOCK_OWNER_FILE_NAME).is_file()
        assert not expired_stale.exists()
        assert not expired_stage.exists()
        assert not expired_cleanup.exists()
        # C1: .rel- prefix is no longer pruned at all.
        assert (unrelated_rel / LOCK_OWNER_FILE_NAME).is_file()
        assert symlink_tombstone.is_symlink()
        assert (external_target / "keep.txt").read_text(encoding="utf-8") == "safe"
    finally:
        lease.release()

    long_kept = tmp_path / ".resource.lock.stale-kept-long"
    _write_owner_record(long_kept, _dead_owner_record("kept-long"))
    os.utime(long_kept, (time.time() - 400, time.time() - 400))
    long_expired = tmp_path / ".resource.lock.stale-expired-long"
    _write_owner_record(long_expired, _dead_owner_record("expired-long"))
    os.utime(long_expired, (time.time() - 950, time.time() - 950))

    with mkdir_lock(lock_path, timeout=600.0):
        assert long_kept.is_dir()
        assert not long_expired.exists()


def test_lost_nfs_rename_reply_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If os.rename succeeds on the server then raises ENOENT on replay, waiter recognizes win."""
    lock_path = tmp_path / "nfs.lock"
    real_rename = os.rename
    dropped_once = False

    def drop_first_reply(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        nonlocal dropped_once
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        if Path(dst) == lock_path and not dropped_once:
            dropped_once = True
            raise FileNotFoundError("simulated lost NFSv3 RENAME reply on retransmit")

    monkeypatch.setattr("os.rename", drop_first_reply)
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    monkeypatch.setattr("os.rename", real_rename)
    try:
        assert dropped_once is True
        assert lock_path.is_dir()
        rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == lease.token
        assert lease.ino == os.lstat(lock_path).st_ino
    finally:
        assert lease.release() is True


def test_pruned_stage_dir_refreshes_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Active waiter refreshes its stage_dir mtime and recovers cleanly if stage_dir vanishes."""
    lock_path = tmp_path / "resource.lock"
    real_prepare = ml._prepare_stage_dir  # pyright: ignore[reportPrivateUsage]

    vanished_once = False

    def vanish_once(path: Path, tok: str) -> tuple[Path, os.stat_result]:
        nonlocal vanished_once
        stage, st = real_prepare(path, tok)
        if not vanished_once:
            vanished_once = True
            ml._remove_flat_dir(stage)  # pyright: ignore[reportPrivateUsage]
        return stage, st

    monkeypatch.setattr(ml, "_prepare_stage_dir", vanish_once)
    lease = acquire_mkdir_lock(lock_path, timeout=0.5, poll_interval=0.01)
    monkeypatch.setattr(ml, "_prepare_stage_dir", real_prepare)
    try:
        assert vanished_once is True
        assert (lock_path / LOCK_OWNER_FILE_NAME).is_file()
    finally:
        assert lease.release() is True

    holder = acquire_mkdir_lock(lock_path, timeout=0.5)
    stage_dirs: list[Path] = []
    refreshed_event = threading.Event()
    real_touch = ml._touch_dir_nofollow  # pyright: ignore[reportPrivateUsage]

    def track_and_backdate(path: Path, tok: str) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok)
        old = time.time() - 1000
        os.utime(stage, (old, old))
        stage_dirs.append(stage)
        return stage, st

    def hooked_touch(path: Path) -> bool:
        ok = real_touch(path)
        if path in stage_dirs:
            refreshed_event.set()
        return ok

    monkeypatch.setattr(ml, "_prepare_stage_dir", track_and_backdate)
    monkeypatch.setattr(ml, "_touch_dir_nofollow", hooked_touch)
    monkeypatch.setattr(ml, "_STAGE_REFRESH_INTERVAL_S", 0.01)

    def release_after_refresh() -> None:
        assert refreshed_event.wait(timeout=5.0)
        holder.release()

    t = threading.Thread(target=release_after_refresh)
    t.start()
    refreshed_lease = acquire_mkdir_lock(lock_path, timeout=5.0, poll_interval=0.01)
    t.join(timeout=5.0)
    assert not t.is_alive()
    try:
        assert refreshed_event.is_set()
        assert len(stage_dirs) == 1
        assert (time.time() - os.lstat(lock_path).st_mtime) < 60.0
    finally:
        assert refreshed_lease.release() is True


def test_windows_transient_permission_error_retries_acquire_release_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "resource.lock"
    real_rename = os.rename
    real_rmdir = os.rmdir
    acquire_attempts = 0
    release_attempts = 0
    rmdir_attempts = 0

    def flaky_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        nonlocal acquire_attempts, release_attempts
        if Path(dst) == lock_path and acquire_attempts < 2:
            acquire_attempts += 1
            raise PermissionError("simulated WinError 5 on acquire")
        if Path(src) == lock_path and release_attempts < 2:
            release_attempts += 1
            raise PermissionError("simulated WinError 32 on release")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def flaky_rmdir(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> None:
        nonlocal rmdir_attempts
        if ".cleanup-" in Path(path).name and rmdir_attempts < 2:
            rmdir_attempts += 1
            raise PermissionError("simulated WinError 32 on cleanup rmdir")
        real_rmdir(path, dir_fd=dir_fd)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.rename", flaky_rename)
    monkeypatch.setattr("os.rmdir", flaky_rmdir)

    lease = acquire_mkdir_lock(lock_path, timeout=0.5, poll_interval=0.01)
    assert acquire_attempts == 2
    assert lease.release() is True
    assert release_attempts == 2
    assert rmdir_attempts == 2
    assert not lock_path.exists()

    def always_denied(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst) == lock_path:
            raise PermissionError("persistent WinError 5")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", always_denied)
    with pytest.raises(LockTimeoutError, match="transient permission error"):
        acquire_mkdir_lock(lock_path, timeout=0.04, poll_interval=0.01)


@pytest.mark.skipif(
    not ml._PINNED_DIR_HANDLES,  # pyright: ignore[reportPrivateUsage]
    reason="POSIX dir_fd pinned inspection path only",
)
def test_local_stale_fd_inspection_race_never_synthesizes_unexpected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Waiter holding an old dir_fd across H1 release + H2 acquire returns absent."""
    lock_path = tmp_path / "resource.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)

    w1_in_scan = threading.Event()
    h2_active = threading.Event()
    real_read_owner = ml._read_owner_file_fd  # pyright: ignore[reportPrivateUsage]
    paused = False

    def hooked_read_owner(dir_fd: int) -> tuple[str, dict[str, object] | None, str]:
        nonlocal paused
        if not paused:
            paused = True
            w1_in_scan.set()
            assert h2_active.wait(timeout=5.0)
        return real_read_owner(dir_fd)

    monkeypatch.setattr(ml, "_read_owner_file_fd", hooked_read_owner)
    inspections: list[_LockInspection] = []
    t = threading.Thread(
        target=lambda: inspections.append(
            ml._inspect_lock_path(lock_path)  # pyright: ignore[reportPrivateUsage]
        )
    )
    t.start()
    assert w1_in_scan.wait(timeout=5.0)

    assert h1.release() is True
    h2 = acquire_mkdir_lock(lock_path, timeout=0.5)
    h2_active.set()
    t.join(timeout=5.0)
    assert not t.is_alive()

    try:
        assert len(inspections) == 1
        assert inspections[0].kind == "absent"
        rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == h2.token
    finally:
        assert h2.release() is True


def test_lease_release_raises_oserror_on_unreadable_lock_and_owner_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EACCES on lock_path or owner.json fails closed as unexpected and raises OSError."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        pytest.skip("chmod 000 does not deny root")

    lock_path = tmp_path / "unreadable.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.1)

    if ml._PINNED_DIR_HANDLES:  # pyright: ignore[reportPrivateUsage]
        real_open = os.open

        def deny_lock_open(
            path: os.PathLike[str] | str,
            flags: int,
            mode: int = 0o777,
            *,
            dir_fd: int | None = None,
        ) -> int:
            if Path(path) == lock_path:
                raise PermissionError("simulated EACCES")
            return real_open(path, flags, mode, dir_fd=dir_fd)

        monkeypatch.setattr("os.open", deny_lock_open)
        with pytest.raises(OSError, match="simulated EACCES"):
            lease.release()
        monkeypatch.setattr("os.open", real_open)

        owner_file = lock_path / LOCK_OWNER_FILE_NAME
        owner_file.chmod(0o000)
        try:
            insp = ml._inspect_lock_path(lock_path)  # pyright: ignore[reportPrivateUsage]
            assert insp.kind == "unexpected"
            with pytest.raises(LockTimeoutError, match="cannot open"):
                acquire_mkdir_lock(lock_path, timeout=0.0)
            with pytest.raises(OSError, match="cannot open"):
                lease.release()
        finally:
            owner_file.chmod(0o644)
            assert lease.release() is True
    else:
        # Windows fallback: simulate unreadable lock_path / owner.json while directory still exists.
        real_path_open: Callable[..., Any] = Path.open

        def deny_owner_open(self: Path, *args: Any, **kwargs: Any) -> Any:
            if self == lock_path / LOCK_OWNER_FILE_NAME:
                raise PermissionError("simulated Windows EACCES on owner.json")
            return real_path_open(self, *args, **kwargs)

        monkeypatch.setattr(Path, "open", deny_owner_open)
        try:
            insp = ml._inspect_lock_path(lock_path)  # pyright: ignore[reportPrivateUsage]
            assert insp.kind == "unexpected"
            with pytest.raises(LockTimeoutError, match="simulated Windows EACCES"):
                acquire_mkdir_lock(lock_path, timeout=0.0)
            with pytest.raises(OSError, match="simulated Windows EACCES"):
                lease.release()
        finally:
            monkeypatch.setattr(Path, "open", real_path_open)
            assert lease.release() is True


def test_orphaned_stale_tombstone_recovers_after_retention_during_contention(
    tmp_path: Path,
) -> None:
    """Expired non-empty .stale-<token> is pruned during contention; fresh one blocks."""
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record("orphantok1"))

    q_dir = tmp_path / ".resource.lock.stale-orphantok1"
    _write_owner_record(q_dir, _dead_owner_record("orphantok1"))
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert q_dir.is_dir()

    old = time.time() - 10_000
    os.utime(q_dir, (old, old))
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        assert (lock_path / LOCK_OWNER_FILE_NAME).is_file()
        assert (q_dir / LOCK_OWNER_FILE_NAME).is_file()
    finally:
        assert lease.release() is True


def test_mkdir_lock_threaded_and_multiprocess_mutual_exclusion_counter_oracle(
    tmp_path: Path,
) -> None:
    """Both multi-thread and multi-process mkdir_lock counters lose zero updates."""
    thread_lock = tmp_path / "thread.lock"
    shared = [0]

    def bump_threads() -> None:
        for _ in range(15):
            with mkdir_lock(thread_lock, timeout=10.0, poll_interval=0.002):
                val = shared[0]
                time.sleep(0.001)
                shared[0] = val + 1

    threads = [threading.Thread(target=bump_threads) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)
        assert not t.is_alive()
    assert shared[0] == 60
    assert not thread_lock.exists()

    lock_path = tmp_path / "counter.lock"
    counter_path = tmp_path / "counter.txt"
    counter_path.write_text("0", encoding="utf-8")

    workers = 4
    increments_per_worker = 15
    worker_script = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from strif import mkdir_lock\n"
        "lock_p, cnt_p, n = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])\n"
        "for _ in range(n):\n"
        "    with mkdir_lock(lock_p, timeout=20.0, poll_interval=0.005):\n"
        "        val = int(cnt_p.read_text(encoding='utf-8'))\n"
        "        time.sleep(0.002)\n"
        "        cnt_p.write_text(str(val + 1), encoding='utf-8')\n"
    )

    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                worker_script,
                str(lock_path),
                str(counter_path),
                str(increments_per_worker),
            ],
            env=_subproc_env(),
        )
        for _ in range(workers)
    ]
    for proc in procs:
        assert proc.wait(timeout=30.0) == 0

    assert int(counter_path.read_text(encoding="utf-8")) == workers * increments_per_worker
    assert not lock_path.exists()


def test_windows_ctypes_ffi_signatures_64bit_handles_and_last_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows kernel32 FFI uses isolated WinDLL(use_last_error=True), 64-bit HANDLE, CloseHandle."""
    win_handle = 0x0000_0001_0000_0042  # > 2**32: would truncate under default c_int restype
    last_error_box = [0]
    set_last_error_calls: list[int] = []
    closed_handles: list[int] = []
    windll_init_args: list[tuple[str, bool]] = []
    exit_code_box = [259]  # STILL_ACTIVE
    open_mode = ["ok"]

    @final
    class _FakeFn:
        def __init__(self, impl: Callable[..., Any]) -> None:
            self.argtypes: Any = None
            self.restype: Any = None
            self._impl = impl

        def __call__(self, *args: Any) -> Any:
            return self._impl(*args)

    @final
    class _FakeKernel32:
        def __init__(self) -> None:
            self.GetTickCount64 = _FakeFn(lambda: 123_456_000)
            self.OpenProcess = _FakeFn(self._open_process)
            self.GetExitCodeProcess = _FakeFn(self._get_exit_code)
            self.GetProcessTimes = _FakeFn(self._get_process_times)
            self.CloseHandle = _FakeFn(self._close_handle)

        def _open_process(self, _access: int, _inherit: int, _pid: int) -> int:
            if open_mode[0] == "access_denied":
                last_error_box[0] = 5
                return 0
            if open_mode[0] == "invalid_param":
                last_error_box[0] = 87
                return 0
            return win_handle

        def _get_exit_code(self, handle: int, code_ptr: Any) -> int:
            assert handle == win_handle
            if open_mode[0] == "exit_code_raises":
                raise RuntimeError("boom inside GetExitCodeProcess")
            ctypes.cast(code_ptr, ctypes.POINTER(ctypes.c_uint32)).contents.value = exit_code_box[0]
            return 1

        def _get_process_times(
            self,
            handle: int,
            c_ptr: Any,
            _e: Any,
            _k: Any,
            _u: Any,
        ) -> int:
            assert handle == win_handle
            # 1700000000.5s since Unix epoch in 100ns FILETIME ticks since 1601-01-01
            ft_val = int((1700000000.5 + 11644473600.0) * 10_000_000)
            ctypes.cast(c_ptr, ctypes.POINTER(ctypes.c_uint64)).contents.value = ft_val
            return 1

        def _close_handle(self, handle: int) -> int:
            closed_handles.append(handle)
            return 1

    fake_k32 = _FakeKernel32()

    def _fake_windll(name: str, *, use_last_error: bool = False) -> _FakeKernel32:
        windll_init_args.append((name, use_last_error))
        return fake_k32

    def _fake_set_last_error(code: int) -> None:
        set_last_error_calls.append(code)
        last_error_box[0] = code

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", _fake_windll, raising=False)
    monkeypatch.setattr(ctypes, "set_last_error", _fake_set_last_error, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error_box[0], raising=False)
    lv._win_kernel32.cache_clear()  # pyright: ignore[reportPrivateUsage]
    lv.local_boot_id.cache_clear()
    try:
        # 1. Boot ID uses isolated WinDLL with explicit restype/argtypes.
        boot = lv.local_boot_id()
        assert boot is not None and boot.startswith("boot:")
        assert windll_init_args == [("kernel32", True)]
        assert fake_k32.OpenProcess.restype is ctypes.c_void_p
        assert fake_k32.CloseHandle.argtypes == [ctypes.c_void_p]
        assert fake_k32.GetTickCount64.restype is ctypes.c_uint64

        # 2. Active 64-bit handle -> (True, create_time, None) and CloseHandle called.
        info = lv.platform_pid_info(4242)
        assert info is not None
        assert info[0] is True
        assert info[1] is not None and abs(info[1] - 1700000000.5) < 1e-3
        assert info[2] is None
        assert closed_handles == [win_handle]
        assert set_last_error_calls[-1] == 0

        # 3. Non-STILL_ACTIVE exit code -> dead (False, None, None).
        exit_code_box[0] = 0
        assert lv.platform_pid_info(4242) == (False, None, None)
        assert closed_handles[-1] == win_handle

        # 4. ERROR_ACCESS_DENIED (5) -> fail-closed alive (True, None, None).
        open_mode[0] = "access_denied"
        assert lv.platform_pid_info(4242) == (True, None, None)

        # 5. ERROR_INVALID_PARAMETER (87) -> dead (False, None, None).
        open_mode[0] = "invalid_param"
        assert lv.platform_pid_info(4242) == (False, None, None)

        # 6. CloseHandle runs in finally even on exception.
        open_mode[0] = "exit_code_raises"
        before = len(closed_handles)
        with pytest.raises(RuntimeError, match="boom"):
            lv.platform_pid_info(4242)
        assert len(closed_handles) == before + 1
        assert closed_handles[-1] == win_handle
    finally:
        lv._win_kernel32.cache_clear()  # pyright: ignore[reportPrivateUsage]
        lv.local_boot_id.cache_clear()


def test_linux_hidepid2_and_ntp_btime_step_immune(monkeypatch: pytest.MonkeyPatch) -> None:
    """Linux /proc hidepid=2 falls through to os.kill(pid, 0) and start_ticks resists NTP steps."""
    real_read_text = Path.read_text
    btime_box = [1000]
    proc_stat_box: list[str | BaseException] = [FileNotFoundError("hidden by hidepid=2")]

    def fake_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        s = self.as_posix()
        if s == "/proc/stat":
            return f"cpu  0 0 0 0\nbtime {btime_box[0]}\n"
        if s == "/proc/4242/stat":
            val = proc_stat_box[0]
            if isinstance(val, BaseException):
                raise val
            return val
        return real_read_text(self, *args, **kwargs)

    def _fake_sysconf(_name: str | int) -> int:
        return 100

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "read_text", fake_read_text)
    monkeypatch.setattr(os, "sysconf", _fake_sysconf, raising=False)

    # 1. hidepid=2: ENOENT on /proc/<pid>/stat + EPERM on os.kill -> True (fail-closed alive).
    def kill_eperm(_pid: int, _sig: int) -> None:
        raise PermissionError("EPERM")

    monkeypatch.setattr(os, "kill", kill_eperm)
    assert lv.probe_local_pid(4242) is True

    # 2. ENOENT + os.kill succeeds -> True.
    def kill_ok(_pid: int, _sig: int) -> None:
        return None

    monkeypatch.setattr(os, "kill", kill_ok)
    assert lv.probe_local_pid(4242) is True

    # 3. ENOENT + ESRCH -> False (proven dead).
    def kill_esrch(_pid: int, _sig: int) -> None:
        raise ProcessLookupError("ESRCH")

    monkeypatch.setattr(os, "kill", kill_esrch)
    assert lv.probe_local_pid(4242) is False

    # 4. linux_boot_time_s is NOT cached across calls.
    assert lv.linux_boot_time_s() == 1000
    btime_box[0] = 1005
    assert lv.linux_boot_time_s() == 1005

    # 5. NTP +5s btime shift does not evict live holder with matching start_ticks.
    proc_stat_box[0] = "4242 (daemon) S " + " ".join(["0"] * 18) + " 500 0 0"
    assert lv.probe_local_pid(4242, expected_create_time=1005.0, expected_start_ticks=500) is True
    # Truly recycled PID with different start_ticks IS detected as dead.
    assert lv.probe_local_pid(4242, expected_create_time=1010.0, expected_start_ticks=999) is False


def test_release_and_quarantine_monotonicity_under_windows_retry_tombstone_and_concurrency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows retry re-inspects, unified .stale-<token> blocks late release, concurrent release serializes."""
    lock_path = tmp_path / "mono.lock"
    real_rename = os.rename

    # 1. Windows PermissionError retry on release_mkdir_lock re-inspects and does NOT evict H2.
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    h2_box: list[MkdirLock] = []
    injected = False

    def win_retry_race_release(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        nonlocal injected
        if Path(src) == lock_path and not injected:
            injected = True
            # Another actor removes H1 and H2 acquires lock_path before H1 retries.
            tmp_det = tmp_path / ".mono.lock.ext-swap"
            real_rename(lock_path, tmp_det)
            ml._remove_flat_dir(tmp_det)  # pyright: ignore[reportPrivateUsage]
            h2_box.append(acquire_mkdir_lock(lock_path, timeout=0.5))
            raise PermissionError("simulated WinError 32")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.rename", win_retry_race_release)
    assert h1.release() is False
    monkeypatch.setattr("os.rename", real_rename)
    monkeypatch.undo()
    assert len(h2_box) == 1
    assert lock_path.is_dir()
    assert (
        json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_box[0].token
    )
    assert h2_box[0].release() is True

    # 2. Windows PermissionError retry on _quarantine_dead_lock re-inspects and does NOT evict H2.
    _write_owner_record(lock_path, _dead_owner_record("dead-win-retry"))
    dead_snap = ml._inspect_lock_path(lock_path)  # pyright: ignore[reportPrivateUsage]
    h2_q: list[MkdirLock] = []
    q_injected = False

    def win_retry_race_quarantine(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        nonlocal q_injected
        if Path(src) == lock_path and not q_injected:
            q_injected = True
            tmp_det = tmp_path / ".mono.lock.ext-qswap"
            real_rename(lock_path, tmp_det)
            ml._remove_flat_dir(tmp_det)  # pyright: ignore[reportPrivateUsage]
            h2_q.append(acquire_mkdir_lock(lock_path, timeout=0.5))
            raise PermissionError("simulated WinError 32 on quarantine")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.rename", win_retry_race_quarantine)
    assert (
        ml._quarantine_dead_lock(lock_path, dead_snap) is False  # pyright: ignore[reportPrivateUsage]
    )
    monkeypatch.setattr("os.rename", real_rename)
    monkeypatch.undo()
    assert len(h2_q) == 1
    assert (
        json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_q[0].token
    )
    assert h2_q[0].release() is True

    # 3. Unified .stale-<token>: delayed non-self release paused after post-guard inspection
    #    is blocked atomically by the tombstone and never touches successor H2.
    dead_late_tok = "dead-late-release-tok"
    _write_owner_record(lock_path, _dead_owner_record(dead_late_tok))
    real_inspect = ml._inspect_lock_path  # pyright: ignore[reportPrivateUsage]
    h2_late: list[MkdirLock] = []
    inspect_calls = 0

    def quarantine_after_post_guard_inspect(path: Path) -> _LockInspection:
        nonlocal inspect_calls
        insp: _LockInspection = real_inspect(path)
        if path == lock_path:
            inspect_calls += 1
            # Call 1 is the initial inspection in release_mkdir_lock; call 2 is the
            # post-guard re-inspection inside _release_non_self right before os.rename.
            if inspect_calls == 2:
                monkeypatch.setattr(ml, "_inspect_lock_path", real_inspect)
                assert (
                    ml._quarantine_dead_lock(lock_path, insp) is True  # pyright: ignore[reportPrivateUsage]
                )
                h2_late.append(acquire_mkdir_lock(lock_path, timeout=0.5))
        return insp

    monkeypatch.setattr(ml, "_inspect_lock_path", quarantine_after_post_guard_inspect)
    assert release_mkdir_lock(lock_path, token=dead_late_tok) is False
    monkeypatch.setattr(ml, "_inspect_lock_path", real_inspect)
    assert len(h2_late) == 1
    assert lock_path.is_dir()
    assert (tmp_path / f".mono.lock.stale-{dead_late_tok}").is_dir()
    assert (
        json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_late[0].token
    )
    assert h2_late[0].release() is True

    # 4. Concurrent in-process release() on the same MkdirLock never deletes successor H2.
    h1_conc = acquire_mkdir_lock(lock_path, timeout=0.5)
    t1_in_rename = threading.Event()
    t2_started = threading.Event()
    h2_conc: list[MkdirLock] = []
    results: list[bool] = []
    first_rename_done = False

    def paced_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        nonlocal first_rename_done
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        if Path(src) == lock_path and not first_rename_done:
            first_rename_done = True
            t1_in_rename.set()
            assert t2_started.wait(timeout=5.0)
            h2_conc.append(acquire_mkdir_lock(lock_path, timeout=0.5))

    monkeypatch.setattr("os.rename", paced_rename)
    t1 = threading.Thread(target=lambda: results.append(h1_conc.release()))
    t2 = threading.Thread(target=lambda: (t2_started.set(), results.append(h1_conc.release())))
    t1.start()
    assert t1_in_rename.wait(timeout=5.0)
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)
    assert not t1.is_alive()
    assert not t2.is_alive()
    monkeypatch.setattr("os.rename", real_rename)
    assert sorted(results) == [False, True]
    assert len(h2_conc) == 1
    assert lock_path.is_dir()
    assert (
        json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_conc[0].token
    )
    assert h2_conc[0].release() is True


def test_post_commit_base_exception_lazy_fs_probe_and_fresh_commit_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uncontended acquire skips .fs-clock probe, refreshes mtime, and releases on BaseException."""
    lock_path = tmp_path / "post.lock"
    probe_calls = 0
    real_probe = ml._probe_fs_now  # pyright: ignore[reportPrivateUsage]

    def spy_probe(parent: Path) -> float:
        nonlocal probe_calls
        probe_calls += 1
        return real_probe(parent)

    monkeypatch.setattr(ml, "_probe_fs_now", spy_probe)
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:
        assert probe_calls == 0
    finally:
        assert lease.release() is True

    # Stale pre-wait stage_dir mtime is refreshed on commit.
    real_prepare = ml._prepare_stage_dir  # pyright: ignore[reportPrivateUsage]

    def backdated_prepare(path: Path, tok: str) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok)
        old = time.time() - 120.0
        os.utime(stage, (old, old))
        return stage, st

    monkeypatch.setattr(ml, "_prepare_stage_dir", backdated_prepare)
    fresh_lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:
        assert (time.time() - os.lstat(lock_path).st_mtime) < 5.0
    finally:
        assert fresh_lease.release() is True
    monkeypatch.setattr(ml, "_prepare_stage_dir", real_prepare)

    # BaseException during post-commit pruning releases the committed lock (no leak).
    def interrupt_prune(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt("simulated interrupt during post-commit prune")

    monkeypatch.setattr(ml, "_prune_expired_sidecars", interrupt_prune)
    with pytest.raises(KeyboardInterrupt):
        acquire_mkdir_lock(lock_path, timeout=0.5)
    assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []


def test_displaced_release_unexpected_dir_validation_touch_symlink_and_stale_fd_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify displaced release, symlink touch, stale-fd error order, and argument validation."""
    # Invalid lock_path names and non-finite / negative timeouts raise ValueError.
    for bad_path in (Path("/"), Path("."), Path(".."), ""):
        with pytest.raises(ValueError, match="invalid lock path name"):
            acquire_mkdir_lock(bad_path, timeout=0.0)
        with pytest.raises(ValueError, match="invalid lock path name"):
            release_mkdir_lock(bad_path)
    for bad_val in (float("nan"), float("inf"), float("-inf"), -0.1):
        with pytest.raises(ValueError, match="timeout"):
            acquire_mkdir_lock(tmp_path / "v.lock", timeout=bad_val)
        with pytest.raises(ValueError, match="poll_interval"):
            acquire_mkdir_lock(tmp_path / "v.lock", timeout=0.0, poll_interval=bad_val)

    # _touch_dir_nofollow returns False on symlink (ELOOP), never True via path.exists().
    real_dir = tmp_path / "real_target"
    real_dir.mkdir()
    sym_dir = tmp_path / "sym_stage"
    sym_dir.symlink_to(real_dir, target_is_directory=True)
    assert ml._touch_dir_nofollow(sym_dir) is False  # pyright: ignore[reportPrivateUsage]

    # Displaced MkdirLock.release() on a different-inode dir lacking owner.json returns False.
    # Allocate the replacement directory while h1 still holds its inode so tmpfs cannot reuse it.
    lock_path = tmp_path / "displaced.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    replacement = tmp_path / "replacement_dir"
    replacement.mkdir()
    if h1.ino:
        assert os.lstat(replacement).st_ino != h1.ino
    assert h1.release() is True
    replacement.rename(lock_path)
    if h1.ino:
        assert h1.release() is False
    with pytest.raises(OSError, match=LOCK_OWNER_FILE_NAME):
        release_mkdir_lock(lock_path)
    lock_path.rmdir()

    # POSIX dir_fd path: status=="error" on an already-detached dir_fd returns "absent".
    if ml._PINNED_DIR_HANDLES:  # pyright: ignore[reportPrivateUsage]
        h2 = acquire_mkdir_lock(lock_path, timeout=0.5)
        real_read = ml._read_owner_file_fd  # pyright: ignore[reportPrivateUsage]

        def detach_and_error(_dir_fd: int) -> tuple[str, dict[str, object] | None, str]:
            monkeypatch.setattr(ml, "_read_owner_file_fd", real_read)
            assert h2.release() is True
            return "error", None, "simulated EIO on detached fd"

        monkeypatch.setattr(ml, "_read_owner_file_fd", detach_and_error)
        assert ml._inspect_lock_path(lock_path).kind == "absent"  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("reclaim_dead", [True, False])
def test_c1_pruner_preserves_unrelated_dirs_and_independent_live_locks(
    tmp_path: Path, reclaim_dead: bool
) -> None:
    """C1 regression: pruner never unlinks unrelated sibling dirs or independent live locks."""
    lock_path = tmp_path / "data.lock"
    old_mtime = time.time() - 3600.0

    # 1. Aged sibling .data.lock.stage-report/ containing owner.json + payload.txt -> both survive.
    report_dir = tmp_path / ".data.lock.stage-report"
    report_dir.mkdir()
    (report_dir / LOCK_OWNER_FILE_NAME).write_text('{"note": "user report"}', encoding="utf-8")
    (report_dir / "payload.txt").write_text("precious payload", encoding="utf-8")
    os.utime(report_dir, (old_mtime, old_mtime))

    # 2. Aged sibling matching 24-hex stage regex with valid v2 owner.json + extra payload.txt -> both survive.
    hex_with_extra_tok = "11223344556677889900aabb"
    hex_with_extra = tmp_path / f".data.lock.stage-{hex_with_extra_tok}"
    extra_rec = _dead_owner_record(hex_with_extra_tok)
    extra_rec["lock_name"] = "data.lock"
    _write_owner_record(hex_with_extra, extra_rec)
    (hex_with_extra / "payload.txt").write_text("keep me", encoding="utf-8")
    os.utime(hex_with_extra, (old_mtime, old_mtime))

    # 3. Aged independent live locks at .data.lock.rel-orders, .data.lock.stage-<24hex>,
    #    .data.lock.stale-orders, and .data.lock.cleanup-<24hex> -> ALL survive and release cleanly.
    live_rel = acquire_mkdir_lock(tmp_path / ".data.lock.rel-orders", timeout=0.5)
    live_stage_hex = acquire_mkdir_lock(
        tmp_path / ".data.lock.stage-abcdef0123456789abcdef01", timeout=0.5
    )
    live_stale = acquire_mkdir_lock(tmp_path / ".data.lock.stale-orders", timeout=0.5)
    live_cleanup_hex = acquire_mkdir_lock(
        tmp_path / ".data.lock.cleanup-fedcba9876543210fedcba98", timeout=0.5
    )
    for lp in (
        live_rel.lock_path,
        live_stage_hex.lock_path,
        live_stale.lock_path,
        live_cleanup_hex.lock_path,
    ):
        os.utime(lp, (old_mtime, old_mtime))

    # 4. Empty sidecar rules: empty .stale-* is skipped; empty .stage-<24hex> and .cleanup-<24hex> are rmdir'd.
    empty_stale = tmp_path / ".data.lock.stale-emptydir"
    empty_stage = tmp_path / ".data.lock.stage-000011112222333344445555"
    empty_cleanup = tmp_path / ".data.lock.cleanup-6666777788889999aaaabbbb"
    for d in (empty_stale, empty_stage, empty_cleanup):
        d.mkdir()
        os.utime(d, (old_mtime, old_mtime))

    try:
        with mkdir_lock(lock_path, timeout=0.5, reclaim_dead=reclaim_dead):
            rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
            assert rec["lock_name"] == "data.lock"

        # Unrelated directories and both files inside them survived intact.
        assert (report_dir / LOCK_OWNER_FILE_NAME).read_text(
            encoding="utf-8"
        ) == '{"note": "user report"}'
        assert (report_dir / "payload.txt").read_text(encoding="utf-8") == "precious payload"
        assert (hex_with_extra / LOCK_OWNER_FILE_NAME).is_file()
        assert (hex_with_extra / "payload.txt").read_text(encoding="utf-8") == "keep me"

        # Empty .stale-* skipped; empty .stage-<24hex> and .cleanup-<24hex> removed via rmdir.
        assert empty_stale.is_dir()
        assert not empty_stage.exists()
        assert not empty_cleanup.exists()

        # All four independent live locks survived intact and release cleanly.
        assert live_rel.lock_path.is_dir()
        assert live_stage_hex.lock_path.is_dir()
        assert live_stale.lock_path.is_dir()
        assert live_cleanup_hex.lock_path.is_dir()
    finally:
        assert live_rel.release() is True
        assert live_stage_hex.release() is True
        assert live_stale.release() is True
        assert live_cleanup_hex.release() is True


def test_c2_interrupted_stage_prune_detaches_first_and_never_publishes_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C2 regression: interrupted pruning between unlink and rmdir cannot let paused waiter publish empty dir."""
    lock_path = tmp_path / "c2.lock"
    real_prepare = ml._prepare_stage_dir  # pyright: ignore[reportPrivateUsage]
    real_rmdir = os.rmdir

    captured_stages: list[tuple[Path, str]] = []
    paused_event = threading.Event()
    resume_event = threading.Event()
    leases: list[MkdirLock] = []
    errors: list[BaseException] = []

    def pause_first_stage(path: Path, tok: str) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok)
        captured_stages.append((stage, tok))
        if len(captured_stages) == 1:
            old = time.time() - (LOCK_QUARANTINE_RETENTION_S + 120.0)
            os.utime(stage, (old, old))
            paused_event.set()
            assert resume_event.wait(timeout=5.0)
        return stage, st

    monkeypatch.setattr(ml, "_prepare_stage_dir", pause_first_stage)

    def waiter1() -> None:
        try:
            leases.append(acquire_mkdir_lock(lock_path, timeout=2.0, poll_interval=0.01))
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=waiter1)
    t1.start()
    assert paused_event.wait(timeout=5.0)
    first_stage, first_tok = captured_stages[0]
    assert (first_stage / LOCK_OWNER_FILE_NAME).is_file()

    # Simulate an interruption between unlink(owner.json) and rmdir() during stage pruning.
    interrupted_cleanup_dirs: list[Path] = []

    def fail_cleanup_rmdir(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> None:
        p = Path(path)
        if ".c2.lock.cleanup-" in p.name:
            interrupted_cleanup_dirs.append(p)
            raise OSError(errno.EIO, "simulated crash between unlink and rmdir")
        real_rmdir(path, dir_fd=dir_fd)

    monkeypatch.setattr("os.rmdir", fail_cleanup_rmdir)
    ml._prune_expired_sidecars(  # pyright: ignore[reportPrivateUsage]
        lock_path, LOCK_QUARANTINE_RETENTION_S, now_s=time.time()
    )
    monkeypatch.setattr("os.rmdir", real_rmdir)

    # The original stage_dir was atomically detached BEFORE unlink(owner.json); only the
    # detached .cleanup-<24hex> dir remains empty on disk.
    assert not first_stage.exists()
    assert len(interrupted_cleanup_dirs) == 1
    assert interrupted_cleanup_dirs[0].is_dir()
    assert list(interrupted_cleanup_dirs[0].iterdir()) == []

    # Resume waiter 1: it observes ENOENT on first_stage, rebuilds a fresh complete stage,
    # and publishes a valid non-empty lock_path that excludes a concurrent timeout=0 acquirer.
    resume_event.set()
    t1.join(timeout=5.0)
    assert not t1.is_alive()
    assert not errors
    assert len(leases) == 1
    lease1 = leases[0]
    try:
        assert len(captured_stages) == 2
        assert lease1.token != first_tok
        assert (lock_path / LOCK_OWNER_FILE_NAME).is_file()
        rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == lease1.token
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
    finally:
        assert lease1.release() is True

    # Also verify a timeout=0 paused waiter whose stage was detached raises LockTimeoutError.
    monkeypatch.setattr(ml, "_prepare_stage_dir", real_prepare)
    captured_zero: list[Path] = []

    def detach_zero_stage(path: Path, tok: str) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok)
        captured_zero.append(stage)
        old = time.time() - (LOCK_QUARANTINE_RETENTION_S + 120.0)
        os.utime(stage, (old, old))
        ml._prune_expired_sidecars(  # pyright: ignore[reportPrivateUsage]
            lock_path, LOCK_QUARANTINE_RETENTION_S, now_s=time.time()
        )
        return stage, st

    monkeypatch.setattr(ml, "_prepare_stage_dir", detach_zero_stage)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert not lock_path.exists()
    assert len(captured_zero) == 1 and not captured_zero[0].exists()


def test_c3_reclaim_hazard_pointer_protects_delayed_reclaimer_and_clean_self_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C3 regression: self-release creates zero .stale-/.reclaiming-, and reclaim guard blocks premature prune."""
    # 1. Normal acquire + self-release creates ZERO .stale-* and ZERO .reclaiming-* files.
    clean_lock = tmp_path / "clean.lock"
    real_rename = os.rename
    seen_targets: list[str] = []

    def spy_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        seen_targets.append(Path(dst).name)
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", spy_rename)
    with mkdir_lock(clean_lock, timeout=0.5):
        assert clean_lock.is_dir()
    monkeypatch.setattr("os.rename", real_rename)
    assert not any(".stale-" in name or ".reclaiming-" in name for name in seen_targets)
    assert list(tmp_path.iterdir()) == []

    # 2. Exact Review C C3 mixed-timeout schedule:
    #    Waiter A (timeout=600s) pauses right before os.rename(lock_path, tombstone) after
    #    publishing its .reclaiming-* guard and verifying identity.
    #    Waiter B reclaims, acquires, and releases.
    #    Tombstone is aged 400s (> 300s retention).
    #    Waiter C acquires with timeout=0 and runs pruning.
    #    Tombstone MUST survive; resuming A MUST fail cleanly without moving C's live lock;
    #    C MUST retain ownership and C.release() MUST return True.
    lock_path = tmp_path / "c3.lock"
    dead_tok = "dead-c3-mixed-tok"
    _write_owner_record(lock_path, _dead_owner_record(dead_tok))
    tombstone = tmp_path / f".c3.lock.stale-{dead_tok}"

    a_tid: list[int | None] = [None]
    a_paused = threading.Event()
    a_resume = threading.Event()
    a_rename_failed = threading.Event()
    a_result: list[str] = []

    def hooked_rename_c3(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(src) == lock_path and Path(dst) == tombstone and threading.get_ident() == a_tid[0]:
            a_paused.set()
            assert a_resume.wait(timeout=5.0)
            try:
                real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            except OSError:
                a_rename_failed.set()
                raise
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def run_waiter_a() -> None:
        a_tid[0] = threading.get_ident()
        try:
            # Long mixed timeout (600s), poll_interval=0.01; Waiter C releases after verifying
            # A's rename failed and C retained ownership, allowing A to acquire sequentially.
            lease_a = acquire_mkdir_lock(lock_path, timeout=600.0, poll_interval=0.01)
            a_result.append(f"acquired:{lease_a.token}")
            assert lease_a.release() is True
        except BaseException as exc:
            a_result.append(f"error:{type(exc).__name__}:{exc}")

    monkeypatch.setattr("os.rename", hooked_rename_c3)
    ta = threading.Thread(target=run_waiter_a)
    ta.start()
    assert a_paused.wait(timeout=5.0)

    # Waiter A's live hazard pointer guard is visible on disk.
    live_guards = list(tmp_path.glob(".c3.lock.reclaiming-*"))
    assert len(live_guards) == 1

    # Waiter B reclaims dead lock, acquires, and cleanly releases.
    lease_b = acquire_mkdir_lock(lock_path, timeout=5.0, poll_interval=0.01)
    assert (tombstone / LOCK_OWNER_FILE_NAME).is_file()
    assert lease_b.release() is True

    # Simulate 400s elapsed time on tombstone (> LOCK_QUARANTINE_RETENTION_S = 300s).
    aged = time.time() - 400.0
    os.utime(tombstone, (aged, aged))

    # Waiter C acquires with timeout=0 (300s prune threshold).
    lease_c = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        # Tombstone MUST NOT have been pruned while A's reclaim guard is active!
        assert (tombstone / LOCK_OWNER_FILE_NAME).is_file()
        assert len(list(tmp_path.glob(".c3.lock.reclaiming-*"))) == 1

        # Resume Waiter A: its stale rename MUST fail atomically against tombstone.
        a_resume.set()
        assert a_rename_failed.wait(timeout=5.0)

        # Waiter C MUST still own lock_path, and A MUST NOT have acquired concurrently.
        assert a_result == []
        assert lock_path.is_dir()
        rec_c = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec_c["token"] == lease_c.token
        assert lease_c.release() is True
    finally:
        a_resume.set()
        ta.join(timeout=5.0)
        monkeypatch.setattr("os.rename", real_rename)

    assert not ta.is_alive()
    assert len(a_result) == 1 and a_result[0].startswith("acquired:")
    assert list(tmp_path.glob(".c3.lock.reclaiming-*")) == []

    # 3. Once Waiter A has finished (no active guard), Waiter D prunes the aged tombstone cleanly!
    with mkdir_lock(lock_path, timeout=0.0):
        assert not tombstone.exists()
    assert list(tmp_path.iterdir()) == []

    # 4. A .reclaiming-* guard owned by a proven-dead local PID is cleaned up and unblocks pruning.
    dead_guard_tok = "dead-guard-target"
    dead_tomb = tmp_path / f".c3.lock.stale-{dead_guard_tok}"
    _write_owner_record(dead_tomb, _dead_owner_record(dead_guard_tok))
    os.utime(dead_tomb, (aged, aged))
    dead_guard = tmp_path / ".c3.lock.reclaiming-0123456789abcdef01234567"
    dead_guard_payload = _dead_owner_record("unused")
    dead_guard_payload["kind"] = "reclaim_guard"
    dead_guard_payload["lock_name"] = "c3.lock"
    dead_guard_payload["target_token"] = dead_guard_tok
    dead_guard.write_text(json.dumps(dead_guard_payload), encoding="utf-8")
    with mkdir_lock(lock_path, timeout=0.0):
        assert not dead_guard.exists()
        assert not dead_tomb.exists()

    # 5. Remote-host guard and corrupt guard both fail closed: left intact and block pruning.
    remote_tok = "remote-guard-target"
    remote_tomb = tmp_path / f".c3.lock.stale-{remote_tok}"
    _write_owner_record(remote_tomb, _dead_owner_record(remote_tok))
    os.utime(remote_tomb, (aged, aged))
    remote_guard = tmp_path / ".c3.lock.reclaiming-abcdef0123456789abcdef01"
    remote_payload = _dead_owner_record("unused")
    remote_payload["host"] = "remote-node.example"
    remote_payload["kind"] = "reclaim_guard"
    remote_payload["lock_name"] = "c3.lock"
    remote_payload["target_token"] = remote_tok
    remote_guard.write_text(json.dumps(remote_payload), encoding="utf-8")
    with mkdir_lock(lock_path, timeout=0.0):
        assert remote_guard.is_file()
        assert remote_tomb.is_dir()
    remote_guard.unlink()

    corrupt_guard = tmp_path / ".c3.lock.reclaiming-111122223333444455556666"
    corrupt_guard.write_text("{not-valid-json", encoding="utf-8")
    with mkdir_lock(lock_path, timeout=0.0):
        assert corrupt_guard.is_file()
        assert remote_tomb.is_dir()
    corrupt_guard.unlink()
    with mkdir_lock(lock_path, timeout=0.0):
        assert not remote_tomb.exists()


def test_c4_linux_dual_unknown_pidns_fails_closed_without_probing_pid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C4 regression: on Linux, both pidns=None fails closed (None) without calling PID probe."""
    probe_called = False
    kill_called = False

    def fail_probe(*_args: object, **_kwargs: object) -> bool | None:
        nonlocal probe_called
        probe_called = True
        raise AssertionError("probe_local_pid must not run when Linux pidns is unknown")

    def fail_kill(*_args: object, **_kwargs: object) -> None:
        nonlocal kill_called
        kill_called = True
        raise AssertionError("os.kill must not run when Linux pidns is unknown")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(lv, "local_boot_id", lambda: "11111111-2222-3333-4444-555555555555")
    monkeypatch.setattr(lv, "local_pidns", lambda: None)
    monkeypatch.setattr(lv, "probe_local_pid", fail_probe)
    monkeypatch.setattr(os, "kill", fail_kill)

    rec: dict[str, object] = {
        "version": 2,
        "token": "dual-none-pidns",
        "host": platform.node(),
        "boot_id": "11111111-2222-3333-4444-555555555555",
        "pidns": None,
        "pid": 2147483647,
        "create_time": 1.0,
    }
    assert lv.probe_owner_liveness(rec) is None
    assert probe_called is False
    assert kill_called is False

    self_rec = dict(rec, pid=os.getpid())
    assert lv.is_current_process_owner(self_rec) is False

    # On non-Linux (e.g. macOS), both pidns=None still proceeds to probe_local_pid.
    non_linux_probed: list[object] = []

    def _record_probe(pid: object, **_kw: object) -> bool:
        non_linux_probed.append(pid)
        return False

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(lv, "probe_local_pid", _record_probe)
    assert lv.probe_owner_liveness(rec) is False
    assert non_linux_probed == [2147483647]


def test_c5_interrupt_immediately_after_rename_releases_lock_and_preserves_other_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C5 regression: KeyboardInterrupt immediately after os.rename releases our lock; pre-rename preserves others."""
    lock_path = tmp_path / "c5.lock"
    real_rename = os.rename
    injected = False

    # 1. Real stage->lock rename commits, then KeyboardInterrupt fires before returning.
    def rename_then_interrupt(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        nonlocal injected
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        if Path(dst) == lock_path and not injected:
            injected = True
            raise KeyboardInterrupt("simulated interrupt immediately after rename")

    monkeypatch.setattr("os.rename", rename_then_interrupt)
    with pytest.raises(KeyboardInterrupt):
        acquire_mkdir_lock(lock_path, timeout=0.5)
    monkeypatch.setattr("os.rename", real_rename)

    assert injected is True
    assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []

    # Immediate retry succeeds cleanly.
    retry_lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert retry_lease.release() is True

    # 2. KeyboardInterrupt BEFORE os.rename succeeds does NOT disturb another holder's lock.
    other = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:

        def interrupt_before_rename(
            src: os.PathLike[str] | str,
            dst: os.PathLike[str] | str,
            *,
            src_dir_fd: int | None = None,
            dst_dir_fd: int | None = None,
        ) -> None:
            if Path(dst) == lock_path:
                raise KeyboardInterrupt("simulated interrupt before rename")
            real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

        monkeypatch.setattr("os.rename", interrupt_before_rename)
        with pytest.raises(KeyboardInterrupt):
            acquire_mkdir_lock(lock_path, timeout=0.5)
        monkeypatch.setattr("os.rename", real_rename)

        assert lock_path.is_dir()
        rec = json.loads((lock_path / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == other.token
        assert not list(tmp_path.glob(".c5.lock.stage-*"))
    finally:
        assert other.release() is True


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX named pipes only")
def test_c6_fifo_owner_file_respects_zero_timeout_without_blocking(tmp_path: Path) -> None:
    """C6 regression: named pipe at lock_path/owner.json fails fast under timeout=0 without blocking."""
    mkfifo: Callable[[Path], None] | None = getattr(os, "mkfifo", None)
    if mkfifo is None:
        pytest.skip("POSIX named pipes only")
    lock_path = tmp_path / "fifo.lock"
    lock_path.mkdir()
    fifo_path = lock_path / LOCK_OWNER_FILE_NAME
    mkfifo(fifo_path)

    script = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from strif import LockTimeoutError, acquire_mkdir_lock\n"
        "p = Path(sys.argv[1])\n"
        "t0 = time.monotonic()\n"
        "try:\n"
        "    acquire_mkdir_lock(p, timeout=0.0)\n"
        "except LockTimeoutError:\n"
        "    elapsed = time.monotonic() - t0\n"
        "    assert elapsed < 1.5, f'blocked for {elapsed:.2f}s'\n"
        "else:\n"
        "    raise AssertionError('expected LockTimeoutError on FIFO owner.json')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(lock_path)],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=3.0,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert stat.S_ISFIFO(os.lstat(fifo_path).st_mode)

    # Also verify a FIFO masquerading as a .reclaiming-* guard does not block pruning.
    fifo_guard = tmp_path / ".fifo.lock.reclaiming-0123456789abcdef01234567"
    mkfifo(fifo_guard)
    stale_dir = tmp_path / ".fifo.lock.stale-oldtok"
    _write_owner_record(stale_dir, _dead_owner_record("oldtok"))
    old = time.time() - (LOCK_QUARANTINE_RETENTION_S + 120.0)
    os.utime(stale_dir, (old, old))
    t0 = time.monotonic()
    ml._prune_expired_sidecars(  # pyright: ignore[reportPrivateUsage]
        lock_path, LOCK_QUARANTINE_RETENTION_S, now_s=time.time()
    )
    assert (time.monotonic() - t0) < 1.5
    assert stat.S_ISFIFO(os.lstat(fifo_guard).st_mode)
    # Fail closed: unreadable/non-regular FIFO guard blocks stale pruning.
    assert stale_dir.is_dir()


def test_c7_relative_lock_path_anchored_across_chdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C7 regression: relative lock paths anchor at acquisition without resolving final symlinks."""
    sub = tmp_path / "sub"
    sub.mkdir()

    # 1. Context manager releases original lock even after body calls os.chdir("sub").
    monkeypatch.chdir(tmp_path)
    with mkdir_lock("path.lock", timeout=0.5):
        assert (tmp_path / "path.lock").is_dir()
        os.chdir(sub)
    assert not (tmp_path / "path.lock").exists()
    assert not (sub / "path.lock").exists()

    # 2. Split acquire_mkdir_lock / release() releases original lock across os.chdir("sub").
    monkeypatch.chdir(tmp_path)
    lease = acquire_mkdir_lock("split.lock", timeout=0.5)
    assert lease.lock_path.is_absolute()
    assert lease.lock_path == Path(os.getcwd()) / "split.lock"
    os.chdir(sub)
    assert lease.release() is True
    assert not (tmp_path / "split.lock").exists()

    # 3. Relative symlink still raises NotADirectoryError (final symlink is NOT resolved).
    monkeypatch.chdir(tmp_path)
    real_dir = tmp_path / "real_target"
    real_dir.mkdir()
    rel_sym = tmp_path / "lock.lnk"
    rel_sym.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock("lock.lnk", timeout=0.0)
    assert rel_sym.is_symlink()

    # 4. Raw trailing "." and ".." components are rejected before normalization.
    for bad_rel in (".", "..", "sub/.", "sub/..", "sub/./", "sub/../"):
        with pytest.raises(ValueError, match="invalid lock path name"):
            acquire_mkdir_lock(bad_rel, timeout=0.0)
        with pytest.raises(ValueError, match="invalid lock path name"):
            release_mkdir_lock(bad_rel)


def test_c8_import_strif_and_mkdir_lock_work_without_ctypes(tmp_path: Path) -> None:
    """C8 regression: strif imports, core ops, and mkdir_lock all work when ctypes/_ctypes are unavailable."""
    assert lv.__file__ is not None
    tree = ast.parse(Path(lv.__file__).read_text(encoding="utf-8"), filename=lv.__file__)
    for node in tree.body:
        if isinstance(node, ast.Import):
            assert all(alias.name.split(".", 1)[0] != "ctypes" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".", 1)[0] != "ctypes"

    script = (
        "import importlib.abc, sys\n"
        "from pathlib import Path\n"
        "class _BlockCtypes(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path, target=None):\n"
        "        root = fullname.split('.', 1)[0]\n"
        "        if root in {'ctypes', '_ctypes'}:\n"
        "            raise ModuleNotFoundError(f'blocked {fullname}')\n"
        "        return None\n"
        "sys.meta_path.insert(0, _BlockCtypes())\n"
        "sys.modules['ctypes'] = None\n"
        "sys.modules['_ctypes'] = None\n"
        "import strif\n"
        "root = Path(sys.argv[1])\n"
        "assert strif.clean_alphanum('a b') == 'a_b'\n"
        "out = root / 'hello.txt'\n"
        "strif.atomic_write_text(out, 'ok')\n"
        "assert out.read_text(encoding='utf-8') == 'ok'\n"
        "lock_p = root / 'noctypes.lock'\n"
        "with strif.mkdir_lock(lock_p, timeout=0.5):\n"
        "    assert lock_p.is_dir()\n"
        "assert not lock_p.exists()\n"
        "assert not list(root.glob('.noctypes.lock.*'))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=10.0,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_c3_concurrent_orphaned_stale_pruners_guarded_by_reclaim_hazard_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit fix 1: .stale-<T> pruning publishes a reclaim guard so concurrent pruners cannot race."""
    lock_path = tmp_path / "orphan.lock"
    tok = "orphan-race-tok-01"
    stale_path = tmp_path / f".orphan.lock.stale-{tok}"
    aged = time.time() - (LOCK_QUARANTINE_RETENTION_S + 120.0)

    # Part A: P2 publishes its .reclaiming-* guard and pauses right before detaching .stale-<T>.
    # A concurrent pruner P1 (and a timeout=0 acquirer) MUST see P2's guard and leave .stale-<T>
    # untouched so no reclaimer can recreate a fresh .stale-<T> underneath P2's paused rename.
    _write_owner_record(lock_path, _dead_owner_record(tok))
    _write_owner_record(stale_path, _dead_owner_record(tok))
    os.utime(stale_path, (aged, aged))

    real_rename = os.rename
    p2_tid: list[int | None] = [None]
    p2_paused = threading.Event()
    p2_resume = threading.Event()
    p2_errors: list[BaseException] = []

    def pause_p2_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(src) == stale_path and threading.get_ident() == p2_tid[0]:
            p2_paused.set()
            assert p2_resume.wait(timeout=5.0)
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def run_p2() -> None:
        p2_tid[0] = threading.get_ident()
        try:
            ml._prune_expired_sidecars(  # pyright: ignore[reportPrivateUsage]
                lock_path, LOCK_QUARANTINE_RETENTION_S, now_s=time.time()
            )
        except BaseException as exc:
            p2_errors.append(exc)

    monkeypatch.setattr("os.rename", pause_p2_rename)
    t_p2 = threading.Thread(target=run_p2)
    t_p2.start()
    try:
        assert p2_paused.wait(timeout=5.0)
        # P2 holds an active .reclaiming-* guard on disk while poised at os.rename.
        assert len(list(tmp_path.glob(".orphan.lock.reclaiming-*"))) == 1

        # Concurrent pruner P1 and timeout=0 acquirer MUST NOT prune .stale-<T> while P2's guard exists.
        ml._prune_expired_sidecars(  # pyright: ignore[reportPrivateUsage]
            lock_path, LOCK_QUARANTINE_RETENTION_S, now_s=time.time()
        )
        assert (stale_path / LOCK_OWNER_FILE_NAME).is_file()
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert (stale_path / LOCK_OWNER_FILE_NAME).is_file()

        p2_resume.set()
        t_p2.join(timeout=5.0)
    finally:
        p2_resume.set()
        t_p2.join(timeout=5.0)
        monkeypatch.setattr("os.rename", real_rename)

    assert not t_p2.is_alive()
    assert not p2_errors
    assert not stale_path.exists()
    assert list(tmp_path.glob(".orphan.lock.reclaiming-*")) == []

    # After P2 finishes, a waiter cleanly quarantines dead lock_path -> fresh .stale-<T> and acquires.
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        assert (stale_path / LOCK_OWNER_FILE_NAME).is_file()
    finally:
        assert lease.release() is True

    # Part B: P2 scans expired .stale-<T> and pauses BEFORE publishing its guard; meanwhile P1
    # prunes the old .stale-<T> and R3 quarantines dead lock_path -> a NEW fresh .stale-<T>.
    # When P2 resumes, it MUST NOT remove R3's newly recreated .stale-<T>.
    _write_owner_record(lock_path, _dead_owner_record(tok))
    os.utime(stale_path, (aged, aged))

    real_publish = ml._publish_reclaim_guard  # pyright: ignore[reportPrivateUsage]
    b_paused = threading.Event()
    b_resume = threading.Event()
    b_tid: list[int | None] = [None]
    b_errors: list[BaseException] = []

    def pause_before_publish(
        lp: Path, target_tok: str, *, raise_on_error: bool = False
    ) -> Path | None:
        if lp == lock_path and target_tok == tok and threading.get_ident() == b_tid[0]:
            b_paused.set()
            assert b_resume.wait(timeout=5.0)
        return real_publish(lp, target_tok, raise_on_error=raise_on_error)

    def run_p2_b() -> None:
        b_tid[0] = threading.get_ident()
        try:
            ml._prune_expired_sidecars(  # pyright: ignore[reportPrivateUsage]
                lock_path, LOCK_QUARANTINE_RETENTION_S, now_s=time.time()
            )
        except BaseException as exc:
            b_errors.append(exc)

    monkeypatch.setattr(ml, "_publish_reclaim_guard", pause_before_publish)
    t_b = threading.Thread(target=run_p2_b)
    t_b.start()
    try:
        assert b_paused.wait(timeout=5.0)
        # P1 prunes the old expired .stale-<T> and R3 quarantines dead lock_path -> fresh .stale-<T>.
        ml._prune_expired_sidecars(  # pyright: ignore[reportPrivateUsage]
            lock_path, LOCK_QUARANTINE_RETENTION_S, now_s=time.time()
        )
        assert not stale_path.exists()
        snap = ml._inspect_lock_path(lock_path)  # pyright: ignore[reportPrivateUsage]
        assert ml._quarantine_dead_lock(lock_path, snap) is True  # pyright: ignore[reportPrivateUsage]
        fresh_ino = os.lstat(stale_path).st_ino

        # Resume P2: fresh mtime check inside _prune_verified_sidecar_dir preserves R3's new .stale-<T>.
        b_resume.set()
        t_b.join(timeout=5.0)
        assert not t_b.is_alive()
        assert not b_errors
        assert (stale_path / LOCK_OWNER_FILE_NAME).is_file()
        assert os.lstat(stale_path).st_ino == fresh_ino
    finally:
        b_resume.set()
        t_b.join(timeout=5.0)
        monkeypatch.setattr(ml, "_publish_reclaim_guard", real_publish)


def test_non_self_release_propagates_oserror_and_retries_windows_utime_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit fix 2: _release_non_self propagates OSError on unwritable parent and retries Windows utime PermissionError."""
    # 1a. POSIX read-only parent (chmod 0o555) propagates OSError and leaves lock_path intact.
    geteuid = getattr(os, "geteuid", None)
    if sys.platform != "win32" and (geteuid is None or geteuid() != 0):
        ro_parent = tmp_path / "ro_parent"
        ro_lock = ro_parent / "ro.lock"
        _write_owner_record(ro_lock, _dead_owner_record("ro-parent-tok"))
        ro_parent.chmod(0o555)
        try:
            with pytest.raises(OSError):
                release_mkdir_lock(ro_lock)
            assert (ro_lock / LOCK_OWNER_FILE_NAME).is_file()
        finally:
            ro_parent.chmod(0o755)
        assert release_mkdir_lock(ro_lock) is True
        assert not ro_lock.exists()

    # 1b. Cross-platform EROFS / ENOSPC during guard publication raises OSError and preserves lock.
    lock_path = tmp_path / "erofs.lock"
    _write_owner_record(lock_path, _dead_owner_record("erofs-tok"))
    real_open = os.open

    def fail_guard_open(
        path: os.PathLike[str] | str,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if ".erofs.lock.cleanup-" in Path(path).name:
            raise OSError(errno.EROFS, "Read-only file system")
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr("os.open", fail_guard_open)
    with pytest.raises(OSError) as exc_info:
        release_mkdir_lock(lock_path)
    monkeypatch.setattr("os.open", real_open)
    assert exc_info.value.errno == errno.EROFS
    assert (lock_path / LOCK_OWNER_FILE_NAME).is_file()
    assert list(tmp_path.glob(".erofs.lock.reclaiming-*")) == []
    assert list(tmp_path.glob(".erofs.lock.cleanup-*")) == []
    assert release_mkdir_lock(lock_path) is True

    # 2. Windows transient PermissionError in _refresh_verified_dead_dir_mtime retries and succeeds
    #    in both _release_non_self and _quarantine_dead_lock.
    real_utime = os.utime
    utime_failures = [0]

    def flaky_utime(path: Any, times: Any = None, **kwargs: Any) -> None:
        if utime_failures[0] < 2:
            utime_failures[0] += 1
            raise PermissionError("simulated transient WinError 32 on utime")
        real_utime(path, times, **kwargs)

    win_lock = tmp_path / "win_utime.lock"
    _write_owner_record(win_lock, _dead_owner_record("win-utime-rel"))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.utime", flaky_utime)
    assert release_mkdir_lock(win_lock) is True
    assert utime_failures[0] == 2
    assert not win_lock.exists()
    assert list(tmp_path.glob(".win_utime.lock.reclaiming-*")) == []

    utime_failures[0] = 0
    _write_owner_record(win_lock, _dead_owner_record("win-utime-q"))
    snap = ml._inspect_lock_path(win_lock)  # pyright: ignore[reportPrivateUsage]
    assert ml._quarantine_dead_lock(win_lock, snap) is True  # pyright: ignore[reportPrivateUsage]
    assert utime_failures[0] == 2
    assert (tmp_path / ".win_utime.lock.stale-win-utime-q" / LOCK_OWNER_FILE_NAME).is_file()
    assert list(tmp_path.glob(".win_utime.lock.reclaiming-*")) == []

    # 3. Persistent Windows PermissionError on utime past deadline raises from _release_non_self
    #    while preserving lock_path and cleaning up its guard.
    def always_fail_utime(_path: Any, _times: Any = None, **_kwargs: Any) -> None:
        raise PermissionError("persistent WinError 32 on utime")

    _write_owner_record(win_lock, _dead_owner_record("win-utime-persist"))
    monkeypatch.setattr(ml, "_WIN_RETRY_S", 0.03)
    monkeypatch.setattr("os.utime", always_fail_utime)
    with pytest.raises(PermissionError, match="persistent WinError 32"):
        release_mkdir_lock(win_lock)
    monkeypatch.setattr("os.utime", real_utime)
    assert (win_lock / LOCK_OWNER_FILE_NAME).is_file()
    assert list(tmp_path.glob(".win_utime.lock.reclaiming-*")) == []

    # 4. Windows utime PermissionError retry re-inspects and does NOT disturb a replacement holder.
    h2_box: list[MkdirLock] = []
    swapped = False
    real_rename = os.rename

    def swap_on_first_utime(path: Any, times: Any = None, **kwargs: Any) -> None:
        nonlocal swapped
        if not swapped:
            swapped = True
            det = tmp_path / ".win_utime.lock.ext-utime-swap"
            real_rename(win_lock, det)
            ml._remove_flat_dir(det)  # pyright: ignore[reportPrivateUsage]
            h2_box.append(acquire_mkdir_lock(win_lock, timeout=0.5))
            raise PermissionError("simulated WinError 32 during concurrent swap")
        real_utime(path, times, **kwargs)

    monkeypatch.setattr(ml, "_WIN_RETRY_S", 1.0)
    monkeypatch.setattr("os.utime", swap_on_first_utime)
    assert release_mkdir_lock(win_lock, token="win-utime-persist") is False
    monkeypatch.setattr("os.utime", real_utime)
    assert len(h2_box) == 1
    assert (
        json.loads((win_lock / LOCK_OWNER_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_box[0].token
    )
    assert h2_box[0].release() is True
