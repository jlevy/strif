"""Tests for zero-dependency `mkdir_lock` directory mutex and stdlib liveness."""

from __future__ import annotations

import ast
import ctypes
import dataclasses
import errno
import importlib
import inspect
import io
import json
import logging
import os
import pickle
import platform
import random
import re
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import FrameType, SimpleNamespace
from typing import Any, Literal, NoReturn, cast, final

import pytest

import strif
from strif import (
    LockHolderState,
    LockLostError,
    LockTimeoutError,
    MkdirLock,
    acquire_mkdir_lock,
    mkdir_lock,
    release_mkdir_lock,
)
from strif.mkdir_locking import (
    DEFAULT_LOCK_POLL_INTERVAL_S,
    DEFAULT_LOCK_TIMEOUT_S,
    LOCK_FORMAT_VERSION,
    LOCK_OWNER_FILE_PREFIX,
    _LockInspection,  # pyright: ignore[reportPrivateUsage]
)

ml: Any = importlib.import_module("strif.mkdir_locking")


def _locktmp(lock_path: Path) -> Path:
    return lock_path.parent / f".{lock_path.name}.locktmp"


def _owner_file(lock_path: Path, token: str) -> Path:
    return lock_path / f"{LOCK_OWNER_FILE_PREFIX}{token}.json"


def _only_owner_file(lock_path: Path) -> Path:
    files = list(lock_path.glob(f"{LOCK_OWNER_FILE_PREFIX}*.json"))
    assert len(files) == 1, f"expected 1 owner file in {lock_path}, got {files}"
    return files[0]


_LABELED_TOKENS: dict[str, str] = {}


def _tok(label: str) -> str:
    """A generated-grammar lock token, stable per label within a test session."""
    return _LABELED_TOKENS.setdefault(label, ml._new_lock_token())


def _operator_release(lock_path: Path) -> bool:
    """The documented operator procedure: read the holder's token, then release exactly it."""
    token = _tok("operator-unreadable")
    try:
        entries = list(lock_path.glob(f"{LOCK_OWNER_FILE_PREFIX}*.json"))
        if len(entries) == 1:
            rec_obj: object = json.loads(entries[0].read_text(encoding="utf-8"))
            if isinstance(rec_obj, dict):
                raw_token = cast("dict[str, object]", rec_obj).get("token")
                if isinstance(raw_token, str):
                    token = raw_token
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return release_mkdir_lock(lock_path, token=token)


def _dead_owner_identity(**overrides: object) -> dict[str, object]:
    owner: dict[str, object] = {
        "pid": 2147483647,
        "host": platform.node(),
        "boot_id": ml._local_boot_id(),
        "pidns": ml._local_pidns(),
        "timens": ml._local_timens() or None,
        "machine_id": ml._local_machine_id(),
        "create_time": 1.0,
        "start_ticks": None,
    }
    owner.update(overrides)
    return owner


def _write_owner_record(
    lock_path: Path, payload: dict[str, object], *, filename: str | None = None
) -> Path:
    lock_path.mkdir(parents=True, exist_ok=True)
    if filename is None:
        raw_tok = payload.get("token")
        tok = (
            raw_tok
            if isinstance(raw_tok, str) and ml._is_valid_token(raw_tok)
            else ml._new_lock_token()
        )
        filename = f"{LOCK_OWNER_FILE_PREFIX}{tok}.json"
    rec_path = lock_path / filename
    rec_path.write_text(json.dumps(payload), encoding="utf-8")
    return rec_path


def _dead_owner_record(
    token: str | None = None,
    *,
    lock_name: str = "resource.lock",
    owner_overrides: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """A schema-valid `owner-<token>.json` record whose owner is a dead local PID."""
    return {
        "format": LOCK_FORMAT_VERSION,
        "lock_name": lock_name,
        "token": token if token is not None else ml._new_lock_token(),
        "owner": _dead_owner_identity(**(owner_overrides or {})),
    }


def _subproc_env() -> dict[str, str]:
    env = os.environ.copy()
    assert strif.__file__ is not None
    src_dir = str(Path(strif.__file__).resolve().parent.parent)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing}" if existing else src_dir
    return env


@pytest.fixture(autouse=True)
def fresh_platform_caches() -> Iterator[None]:
    """
    Recompute the cached platform reads after each test. A test that impersonates another
    platform (`sys.platform = "win32"`) would otherwise leave the value it read cached for
    every later test, so a test's outcome could depend on which tests ran before it.
    """
    yield
    for name in ("_local_boot_id", "_win_kernel32", "_macos_libc"):
        clear = getattr(getattr(ml, name), "cache_clear", None)
        if clear is not None:
            clear()
    ml._clear_identity_cache()
    ml._LAST_PRUNE_MONO.clear()


def test_mkdir_locking_is_zero_dependency_stdlib_only() -> None:
    """mkdir_locking.py imports only Python stdlib and matches the trimmed v4.0.0 export surface."""
    assert strif.__file__ is not None
    assert ml.__file__ is not None
    source_path = Path(ml.__file__)
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(source_path))

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, (
                f"unexpected relative import in {source_path.name}: {node.module}"
            )
            assert node.module is not None
            imported_roots.add(node.module.split(".", 1)[0])

    non_stdlib = imported_roots - sys.stdlib_module_names
    assert not non_stdlib, f"non-stdlib imports found in {source_path.name}: {sorted(non_stdlib)}"

    top_level_locking_exports = (
        "LockHolderState",
        "LockLostError",
        "LockTimeoutError",
        "MkdirLock",
        "acquire_mkdir_lock",
        "release_mkdir_lock",
        "mkdir_lock",
    )
    submodule_constants = (
        "DEFAULT_LOCK_TIMEOUT_S",
        "DEFAULT_LOCK_POLL_INTERVAL_S",
        "LOCK_OWNER_FILE_PREFIX",
        "LOCK_FORMAT_VERSION",
    )
    assert set(ml.__all__) == set(top_level_locking_exports) | set(submodule_constants)
    for name in top_level_locking_exports:
        assert name in strif.__all__
        assert hasattr(strif, name)
        assert getattr(strif, name) is getattr(ml, name)
    for const_name in submodule_constants:
        assert const_name not in strif.__all__
        assert not hasattr(strif, const_name)
        assert hasattr(ml, const_name)

    # Obsolete v0 / pre-refactor symbols must be absent.
    for removed in ("LOCK_INFO_FILE_NAME", "LOCK_INSTANCE_ID_ENV"):
        assert not hasattr(ml, removed)
        assert not hasattr(strif, removed)

    # The submodule name differs from every export, so `import strif.mkdir_locking` binds the
    # module and `strif.mkdir_lock` is unambiguously the context manager function.
    import strif.mkdir_locking as mkdir_locking_module

    assert mkdir_locking_module is ml
    assert callable(strif.mkdir_lock)
    assert strif.mkdir_lock is ml.mkdir_lock
    assert LOCK_FORMAT_VERSION == "mkdir_lock/v1.0"
    assert LOCK_OWNER_FILE_PREFIX == "owner-"
    assert LockHolderState is ml.LockHolderState

    assert DEFAULT_LOCK_TIMEOUT_S > 0
    assert DEFAULT_LOCK_POLL_INTERVAL_S > 0
    assert ml._SIDECAR_RETENTION_S > 0
    assert issubclass(LockTimeoutError, RuntimeError)
    assert not issubclass(LockTimeoutError, OSError)


def test_context_manager_releases_lock_and_leaves_parent_clean(tmp_path: Path) -> None:
    lock_path = tmp_path / "nested" / "resource.lock"

    # Supports str, Path, and custom os.PathLike[str]. Missing parents are an error unless
    # make_parents=True, like the other strif file APIs.
    @final
    class _PathWrapper:
        def __init__(self, inner: Path) -> None:
            self._inner = inner

        def __fspath__(self) -> str:
            return str(self._inner)

    with pytest.raises(FileNotFoundError, match="make_parents=True"):
        with mkdir_lock(str(lock_path)):
            pytest.fail("acquired a lock under a missing parent directory")
    assert not lock_path.parent.exists()

    with mkdir_lock(str(lock_path), make_parents=True) as lease:
        assert isinstance(lease, MkdirLock)
        assert lease.lock_path == lock_path
        assert not hasattr(lease, "dev") and not hasattr(lease, "ino") and not hasattr(lease, "pid")
        assert lock_path.is_dir()
        owner_file = _owner_file(lock_path, lease.token)
        assert owner_file.is_file()
        assert list(lock_path.parent.iterdir()) == [lock_path]
        rec = json.loads(owner_file.read_text(encoding="utf-8"))
        assert rec["format"] == LOCK_FORMAT_VERSION
        assert rec["owner"]["pid"] == os.getpid()
        assert rec["owner"]["boot_id"] == ml._local_boot_id()
        assert isinstance(rec["owner"]["create_time"], float)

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

    with mkdir_lock(lock_path) as held, pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.05, poll_interval=0.01)

    msg = str(exc_info.value)
    assert "0.05s" in msg
    assert f"pid={os.getpid()}" in msg
    assert f"host={platform.node()!r}" in msg
    assert f"token={held.token}" in msg
    assert "age=" in msg
    # The holder is this process (a nested acquire): the message says that the lock is not
    # reentrant, not "wait for it", and offers no release of a lock in use.
    assert "this process holds the lock, and the lock is not reentrant" in msg
    assert "wait for it" not in msg
    assert "release_mkdir_lock" not in msg
    assert "removing it" not in msg
    assert exc_info.value.lock_path == lock_path
    assert exc_info.value.holder_token == held.token
    assert exc_info.value.holder_state == "running"

    # A holder that cannot be proven dead (here, on another host) is the operator's case:
    # the message says so and names the token-bound release, never a bare "remove it".
    remote = _tok("diagnostics-remote")
    _write_owner_record(
        lock_path, _dead_owner_record(remote, owner_overrides={"host": "elsewhere.example"})
    )
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0)
    msg = str(exc_info.value)
    assert "cannot prove that the holder has exited" in msg
    assert f"release_mkdir_lock({str(lock_path)!r}, token={remote!r})" in msg
    assert "removing it" not in msg
    assert exc_info.value.holder_state == "unknown"
    assert _operator_release(lock_path) is True

    # A holder proven dead that `reclaim_dead=False` leaves in place is named as such.
    dead = _tok("diagnostics-dead")
    _write_owner_record(lock_path, _dead_owner_record(dead))
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0, reclaim_dead=False)
    msg = str(exc_info.value)
    assert "the holder is not running" in msg
    assert "reclaim_dead=False" in msg
    assert f"release_mkdir_lock({str(lock_path)!r}, token={dead!r})" in msg
    assert exc_info.value.holder_state == "dead"
    assert _operator_release(lock_path) is True


def _start_idle_child() -> subprocess.Popen[str]:
    """A live child process that waits until its stdin closes."""
    child = subprocess.Popen(
        [sys.executable, "-c", "import sys; print('ready', flush=True); sys.stdin.read()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert child.stdout is not None
    assert child.stdout.readline().strip() == "ready"
    return child


def _stop_child(child: subprocess.Popen[str]) -> None:
    assert child.stdin is not None
    child.stdin.close()
    child.wait(timeout=15.0)
    if child.stdout is not None:
        child.stdout.close()


def test_timeout_says_running_only_for_a_verified_holder(tmp_path: Path) -> None:
    """
    "Running" needs a live process with the holder's PID and recorded start time; then no
    release call is offered. A live process with the holder's PID whose start cannot be
    checked (null start times, or a process this reader cannot inspect) could not be told
    apart from a reused PID, so the holder could not be proven dead and the release call
    is named.
    """
    lock_path = tmp_path / "verified.lock"
    child = _start_idle_child()
    try:
        own = ml._build_owner_identity()
        child_ct, child_ticks = ml._process_identity_times(child.pid)
        token = _tok("verified-running")
        _write_owner_record(
            lock_path,
            _dead_owner_record(
                token,
                lock_name=lock_path.name,
                owner_overrides={
                    **own,
                    "pid": child.pid,
                    "create_time": child_ct,
                    "start_ticks": child_ticks,
                },
            ),
        )
        with pytest.raises(LockTimeoutError) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        msg = str(exc_info.value)
        assert "the holder is running on this machine" in msg
        assert "wait for it, or pass a longer timeout" in msg
        assert "release_mkdir_lock" not in msg
        assert exc_info.value.holder_state == "running"
        assert _operator_release(lock_path) is True

        # The same live PID with null start times (a writer that could not compute them).
        token = _tok("unverified-null-times")
        _write_owner_record(
            lock_path,
            _dead_owner_record(
                token,
                lock_name=lock_path.name,
                owner_overrides={**own, "pid": child.pid, "create_time": None, "start_ticks": None},
            ),
        )
        with pytest.raises(LockTimeoutError) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        msg = str(exc_info.value)
        assert "a process with the holder's PID exists on this machine" in msg
        assert "cannot prove that the holder has exited" in msg
        assert "the holder is running" not in msg
        assert f"release_mkdir_lock({str(lock_path)!r}, token={token!r})" in msg
        assert exc_info.value.holder_state == "unknown"
        assert lock_path.is_dir()
        assert _operator_release(lock_path) is True
    finally:
        _stop_child(child)
    assert list(tmp_path.iterdir()) == []


def test_timeout_cannot_prove_dead_a_holder_pid_it_cannot_inspect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A record whose start is earlier than the live process's would prove PID reuse, but a
    reader that cannot inspect the process (`/proc` with `hidepid=2` hides it, and
    `kill(pid, 0)` gives `EPERM`) keeps it alive under rule 6.3. The timeout says that the
    holder could not be proven dead and names the release call, not "wait for it".
    """
    lock_path = tmp_path / "hidden.lock"
    hidden_pid = 2147483646
    real_info, real_kill = ml._platform_pid_info, os.kill

    def hidden_info(pid: int, **kwargs: object) -> object:
        return None if pid == hidden_pid else real_info(pid, **kwargs)

    def eperm_kill(pid: int, sig: int) -> None:
        if pid == hidden_pid:
            raise PermissionError(errno.EPERM, "Operation not permitted")
        real_kill(pid, sig)

    monkeypatch.setattr(ml, "_platform_pid_info", hidden_info)
    monkeypatch.setattr(os, "kill", eperm_kill)
    token = _tok("hidden-holder")
    _write_owner_record(
        lock_path,
        _dead_owner_record(
            token,
            lock_name=lock_path.name,
            owner_overrides={"pid": hidden_pid, "create_time": 1.0, "start_ticks": 1},
        ),
    )
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0)
    msg = str(exc_info.value)
    if sys.platform.startswith("linux") or sys.platform == "darwin":
        assert "a process with the holder's PID exists on this machine" in msg
    assert "cannot prove that the holder has exited" in msg
    assert "the holder is running" not in msg
    assert f"release_mkdir_lock({str(lock_path)!r}, token={token!r})" in msg
    assert exc_info.value.holder_state == "unknown"
    assert lock_path.is_dir()
    assert _operator_release(lock_path) is True


def test_timeout_names_why_a_dead_holder_was_not_reclaimed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A proven-dead holder that was not reclaimed is reported with the reason: a denied
    reclaim (another user's lock) says permission denied, not the timeout, and a reclaim
    that did not finish in time says so. Both name the release call.
    """
    lock_path = tmp_path / "dead.lock"
    for outcome, expected in [
        ("denied", "may not reclaim its lock (permission denied;"),
        ("failed", "was not reclaimed before the timeout: retry"),
    ]:
        token = _tok(f"dead-not-reclaimed-{outcome}")
        _write_owner_record(lock_path, _dead_owner_record(token, lock_name=lock_path.name))

        def fixed_outcome(*_args: object, _outcome: str = outcome, **_kwargs: object) -> str:
            return _outcome

        with monkeypatch.context() as patched, pytest.raises(LockTimeoutError) as exc_info:
            patched.setattr(ml, "_reclaim_dead_lock", fixed_outcome)
            acquire_mkdir_lock(lock_path, timeout=0.05, poll_interval=0.01)
        msg = str(exc_info.value)
        assert "the holder is not running" in msg
        assert expected in msg
        if outcome == "denied":
            assert "before the timeout" not in msg
        assert f"release_mkdir_lock({str(lock_path)!r}, token={token!r})" in msg
        assert exc_info.value.holder_state == "dead"
        assert _operator_release(lock_path) is True


def test_timeout_holder_state_for_a_contended_or_invalid_lock_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No valid lock at timeout: `contended` if it was changing hands, `invalid` if not a lock."""
    lock_path = tmp_path / "states.lock"
    real_rename = os.rename

    def contended_rename(src: object, dst: object, **kwargs: object) -> None:
        # The lock changes hands at every attempt: the commit rename finds it taken, and
        # the inspection right after finds it released again.
        if os.fspath(cast(str, dst)) == os.fspath(lock_path):
            raise FileExistsError(errno.EEXIST, "File exists", os.fspath(cast(str, dst)))
        real_rename(cast(str, src), cast(str, dst), **cast("dict[str, Any]", kwargs))

    with monkeypatch.context() as patched, pytest.raises(LockTimeoutError) as exc_info:
        patched.setattr(os, "rename", contended_rename)
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert "contended by another process" in str(exc_info.value)
    assert exc_info.value.holder_token is None
    assert exc_info.value.holder_state == "contended"
    assert list(tmp_path.iterdir()) == []

    lock_path.mkdir()
    (lock_path / "foreign.txt").write_text("not a lock record", encoding="utf-8")
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert "is not a valid" in str(exc_info.value)
    assert exc_info.value.holder_token is None
    assert exc_info.value.holder_state == "invalid"


def test_two_waiters_dead_reclaim_aba_never_admits_two_holders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two waiters racing on a dead lock cannot evict the winner's successor."""
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record(_tok("dead-token-0001")))

    w2_paused = threading.Event()
    w1_acquired = threading.Event()
    w2_finished = threading.Event()
    acquired: list[MkdirLock] = []
    errors: list[Exception] = []
    results_lock = threading.Lock()
    real_reclaim = ml._reclaim_dead_lock
    call_count = 0

    def gated_reclaim(
        path: Path,
        inspection: _LockInspection,
        *,
        own_uid: int | None = None,
        deadline: float | None = None,
    ) -> str:
        nonlocal call_count
        with results_lock:
            call_count += 1
            num = call_count
        if num == 1:
            w2_paused.set()
            assert w1_acquired.wait(timeout=5.0)
        return real_reclaim(path, inspection, own_uid=own_uid, deadline=deadline)

    monkeypatch.setattr(ml, "_reclaim_dead_lock", gated_reclaim)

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
        rec = json.loads(_only_owner_file(lock_path).read_text(encoding="utf-8"))
        assert rec["token"] == w1.token
        assert not _locktmp(lock_path).exists()
    finally:
        for lease in acquired:
            lease.release()


def test_evicted_holder_late_release_cannot_delete_successor_lock(tmp_path: Path) -> None:
    """Displaced holder releasing after replacement must not delete the successor's lock."""
    lock_path = tmp_path / "resource.lock"

    holder1 = acquire_mkdir_lock(lock_path, timeout=0.1)
    assert _operator_release(lock_path) is True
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
    assert not _locktmp(symlink_lock).exists()

    with pytest.raises(OSError, match="symlink"):
        release_mkdir_lock(symlink_lock, token=_tok("any"))
    assert sentinel.read_text(encoding="utf-8") == "precious"

    regular = tmp_path / "file.lock"
    regular.write_text("not a dir", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(regular, timeout=0.2, poll_interval=0.01)
    assert regular.read_text(encoding="utf-8") == "not a dir"
    with pytest.raises(OSError, match="not a directory"):
        release_mkdir_lock(regular, token=_tok("any"))

    nested_lock = tmp_path / "nested.lock"
    (nested_lock / "foreign_subdir").mkdir(parents=True)
    keep = nested_lock / "foreign_subdir" / "data.txt"
    keep.write_text("intact", encoding="utf-8")
    with pytest.raises(LockTimeoutError, match="unexpected entry"):
        acquire_mkdir_lock(nested_lock, timeout=0.04, poll_interval=0.01)
    assert keep.read_text(encoding="utf-8") == "intact"
    with pytest.raises(OSError, match="unexpected entry"):
        release_mkdir_lock(nested_lock, token=_tok("any"))


def test_windows_file_exists_and_permission_error_raise_not_a_dir_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows FileExistsError/PermissionError on file or symlink raises NotADirectoryError immediately."""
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
    """Windows NTFS directory junction (S_IFDIR + REPARSE_POINT) is never traversed or unlinked."""
    target = tmp_path / "victim_target"
    target.mkdir()
    victim_tok = _tok("victim-tok")
    victim_owner = _write_owner_record(target, _dead_owner_record(victim_tok, lock_name="res.lock"))

    junction_lock = tmp_path / "res.lock"
    junction_lock.symlink_to(target, target_is_directory=True)
    junc_locktmp = _locktmp(junction_lock)
    junc_locktmp.mkdir()
    junction_sidecar = junc_locktmp / f"stage-{victim_tok}"
    junction_sidecar.symlink_to(target, target_is_directory=True)

    real_lstat = os.lstat
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

    def _make_junction_stat(st: os.stat_result) -> Any:
        return SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o755,
            st_dev=st.st_dev,
            st_ino=st.st_ino,
            st_mtime=time.time() - 10_000.0,
            st_ctime=time.time() - 10_000.0,
            st_size=0,
            st_file_attributes=reparse_flag,
            st_reparse_tag=0xA0000003,
        )

    def win_junction_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> Any:
        st = real_lstat(path, dir_fd=dir_fd)
        if Path(path) in {junction_sidecar, junction_lock}:
            return _make_junction_stat(st)
        return st

    monkeypatch.setattr("os.lstat", win_junction_lstat)

    # 1. _remove_flat_dir refuses the junction and leaves victim_target/owner-*.json intact.
    with pytest.raises(NotADirectoryError):
        ml._remove_flat_dir(junction_sidecar)
    assert victim_owner.is_file()

    # 2. _prune_expired_sidecars skips the expired junction sidecar and never unlinks target.
    ml._prune_expired_sidecars(
        junction_lock,
        ml._SIDECAR_RETENTION_S,
        now_s=time.time(),
    )
    assert victim_owner.is_file()

    # 3. _inspect_lock_path reports not_a_dir, _touch_dir_nofollow returns False, release raises NotADirectoryError.
    assert ml._inspect_lock_path(junction_lock).kind == "not_a_dir"
    assert ml._touch_dir_nofollow(junction_lock) is False
    with pytest.raises(NotADirectoryError):
        release_mkdir_lock(junction_lock, token=_tok("any"))
    assert victim_owner.is_file()


def test_malformed_owner_json_huge_ints_and_deep_nesting_fail_closed(tmp_path: Path) -> None:
    """Huge JSON ints (10**400 / 5000 digits) and deep nesting fail closed."""
    # 1. create_time = 10**400 overflows float(): the owner is invalid, never probed.
    assert ml._validate_owner(_dead_owner_identity(create_time=10**400)) is None

    overflow_lock = tmp_path / "overflow.lock"
    overflow_tok = _tok("live-overflow-tok")
    live_overflow_rec: dict[str, object] = {
        "format": LOCK_FORMAT_VERSION,
        "token": overflow_tok,
        "lock_name": "overflow.lock",
        "owner": {
            "host": platform.node(),
            "boot_id": ml._local_boot_id(),
            "pidns": ml._local_pidns(),
            "timens": ml._local_timens() or None,
            "machine_id": ml._local_machine_id(),
            "pid": os.getpid(),
            "create_time": 10**400,
            "start_ticks": None,
        },
    }
    overflow_file = _write_owner_record(overflow_lock, live_overflow_rec)
    with pytest.raises(LockTimeoutError, match="invalid owner"):
        acquire_mkdir_lock(overflow_lock, timeout=0.0)
    with pytest.raises(OSError, match="invalid owner"):
        _operator_release(overflow_lock)
    assert overflow_file.is_file()

    # 2. 5000-digit integer JSON triggers ValueError (int_max_str_digits) in json.loads.
    bigint_bytes = b'{"format":"mkdir_lock/v1.0","token":"bigint-tok","x":' + (b"9" * 5000) + b"}"
    assert ml._parse_owner_record(bigint_bytes) is None
    bigint_lock = tmp_path / "bigint.lock"
    bigint_lock.mkdir()
    _owner_file(bigint_lock, _tok("bigint-tok")).write_bytes(bigint_bytes)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(bigint_lock, timeout=0.0)

    # 3. Deeply nested JSON triggers RecursionError unless caught.
    nested_bytes = (b"[" * 5000) + (b"]" * 5000)
    assert ml._parse_owner_record(nested_bytes) is None


def test_prepare_stage_dir_nfs_close_error_no_double_close_no_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NFS close() ENOSPC is not double-closed, not masked by EBADF, and cleans stage_dir."""
    lock_path = tmp_path / "nfs.lock"
    real_open = os.open
    real_close = os.close
    open_fds: set[int] = set()
    record_fds: set[int] = set()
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
        if Path(path).name.startswith(LOCK_OWNER_FILE_PREFIX):
            record_fds.add(opened)
        return opened

    def nfs_close_enospc(fd: int) -> None:
        nonlocal failed_once
        if fd not in open_fds:
            double_closed.append(fd)
        open_fds.discard(fd)
        if not failed_once and fd in record_fds:
            failed_once = True
            real_close(fd)  # kernel closed fd even though close() returned ENOSPC
            raise OSError(errno.ENOSPC, "No space left on device")
        real_close(fd)

    monkeypatch.setattr("os.open", track_open)
    monkeypatch.setattr("os.close", nfs_close_enospc)
    with pytest.raises(OSError) as exc_info:
        ml._prepare_stage_dir(lock_path, ml._new_lock_token())
    monkeypatch.setattr("os.close", real_close)
    monkeypatch.setattr("os.open", real_open)

    assert exc_info.value.errno == errno.ENOSPC
    assert not double_closed, f"fd was double-closed: {double_closed}"
    assert not open_fds, f"fd leaked: {open_fds}"
    assert not _locktmp(lock_path).exists(), "locktmp leaked after close() failure"


def test_windows_inspect_transient_oserror_race_and_owner_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows fallback re-lstats on OSError and caps owner-<token>.json reads."""
    lock_path = tmp_path / "winrace.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    real_read = ml._read_regular_file
    injected = False

    def race_read(
        path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
    ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
        nonlocal injected
        if path == _owner_file(lock_path, h1.token) and not injected:
            injected = True
            assert h1.release() is True
            raise PermissionError(errno.EACCES, "simulated WinError 32 during concurrent rename")
        return real_read(path, max_bytes)

    monkeypatch.setattr(ml, "_read_regular_file", race_read)
    insp = ml._inspect_lock_path(lock_path)
    monkeypatch.setattr(ml, "_read_regular_file", real_read)
    assert not lock_path.exists()
    assert insp.kind == "absent"

    # Hard byte cap: even if lstat reports small st_size before file grows, read is bounded.
    oversized_lock = tmp_path / "oversized.lock"
    oversized_lock.mkdir()
    owner_file = _owner_file(oversized_lock, _tok("oversized"))
    owner_file.write_bytes(b"{" + (b" " * (ml._MAX_OWNER_BYTES + 128)) + b"}")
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
    oversized_insp = ml._inspect_lock_path(oversized_lock)
    assert oversized_insp.kind == "unexpected"
    assert "exceeds max size" in oversized_insp.detail


def test_reclaim_dead_policy_and_live_host_stdlib_liveness(tmp_path: Path) -> None:
    """Verify real stdlib process liveness (self, exited child, zombie, recycled, EPERM, scope)."""
    lock_path = tmp_path / "scoped.lock"
    my_create_time, my_start_ticks = ml._process_identity_times(os.getpid())
    assert my_create_time is not None
    assert ml._local_boot_id() is not None
    assert ml._probe_local_pid(os.getpid(), expected_create_time=my_create_time) is True

    # 1. Dead same-scope PID with reclaim_dead=False -> NEVER reclaimed.
    _write_owner_record(
        lock_path, _dead_owner_record(_tok("dead-no-reclaim"), lock_name=lock_path.name)
    )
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
    child_ct, child_ticks = ml._process_identity_times(child.pid)
    assert (
        ml._probe_local_pid(
            child.pid, expected_create_time=child_ct, expected_start_ticks=child_ticks
        )
        is True
    )
    # Signal child to exit WITHOUT reaping it yet (zombie state on POSIX / exited handle on Windows).
    child.stdin.close()
    deadline = time.monotonic() + 5.0
    while (
        ml._probe_local_pid(
            child.pid, expected_create_time=child_ct, expected_start_ticks=child_ticks
        )
        is True
    ):
        assert time.monotonic() < deadline, "child did not exit in time"
        time.sleep(0.01)
    assert (
        ml._probe_local_pid(
            child.pid, expected_create_time=child_ct, expected_start_ticks=child_ticks
        )
        is False
    )
    _write_owner_record(
        lock_path,
        {
            "format": LOCK_FORMAT_VERSION,
            "token": _tok("exited-child-tok"),
            "lock_name": lock_path.name,
            "owner": {
                "host": platform.node(),
                "boot_id": ml._local_boot_id(),
                "pidns": ml._local_pidns(),
                "timens": ml._local_timens() or None,
                "machine_id": ml._local_machine_id(),
                "pid": child.pid,
                "create_time": child_ct,
                "start_ticks": child_ticks,
            },
        },
    )
    try:
        lease = acquire_mkdir_lock(lock_path, timeout=0.0)
        assert lease.release() is True
    finally:
        child.stdout.close()
        child.wait(timeout=5.0)
    assert (
        ml._probe_local_pid(
            child.pid, expected_create_time=child_ct, expected_start_ticks=child_ticks
        )
        is False
    )

    # 4. Live same-scope PID -> NEVER evicted by age even if backdated hours.
    _write_owner_record(
        lock_path,
        {
            "format": LOCK_FORMAT_VERSION,
            "token": _tok("live-local-1"),
            "lock_name": lock_path.name,
            "owner": {
                "host": platform.node(),
                "boot_id": ml._local_boot_id(),
                "pidns": ml._local_pidns(),
                "timens": ml._local_timens() or None,
                "machine_id": ml._local_machine_id(),
                "pid": os.getpid(),
                "create_time": my_create_time,
                "start_ticks": None,
            },
        },
    )
    old = time.time() - 7200
    os.utime(lock_path, (old, old))
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert _operator_release(lock_path) is True

    # 5. Recycled PID: on Linux `start_ticks` proves reuse (while `create_time`-only fails closed
    #    as unknown due to NTP `btime` shifts); on macOS/Windows `create_time` proves reuse.
    if sys.platform.startswith("linux"):
        _write_owner_record(
            lock_path,
            {
                "format": LOCK_FORMAT_VERSION,
                "token": _tok("recycled-pid-ct-only"),
                "lock_name": lock_path.name,
                "owner": {
                    "host": platform.node(),
                    "boot_id": ml._local_boot_id(),
                    "pidns": ml._local_pidns(),
                    "timens": ml._local_timens() or None,
                    "machine_id": ml._local_machine_id(),
                    "pid": os.getpid(),
                    "create_time": my_create_time - 30.0,
                    "start_ticks": None,
                },
            },
        )
        with pytest.raises(LockTimeoutError) as ct_only_exc:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert ct_only_exc.value.holder_state == "unknown"
        assert _operator_release(lock_path) is True
        if my_start_ticks is not None and my_start_ticks > 0:
            _write_owner_record(
                lock_path,
                {
                    "format": LOCK_FORMAT_VERSION,
                    "token": _tok("recycled-pid-ticks"),
                    "lock_name": lock_path.name,
                    "owner": {
                        "host": platform.node(),
                        "boot_id": ml._local_boot_id(),
                        "pidns": ml._local_pidns(),
                        "timens": ml._local_timens() or None,
                        "machine_id": ml._local_machine_id(),
                        "pid": os.getpid(),
                        "create_time": my_create_time - 30.0,
                        "start_ticks": my_start_ticks - 1,
                    },
                },
            )
            lease = acquire_mkdir_lock(lock_path, timeout=0.0)
            assert lease.release() is True
    else:
        _write_owner_record(
            lock_path,
            {
                "format": LOCK_FORMAT_VERSION,
                "token": _tok("recycled-pid-1"),
                "lock_name": lock_path.name,
                "owner": {
                    "host": platform.node(),
                    "boot_id": ml._local_boot_id(),
                    "pidns": ml._local_pidns(),
                    "timens": ml._local_timens() or None,
                    "machine_id": ml._local_machine_id(),
                    "pid": os.getpid(),
                    "create_time": my_create_time - 30.0,
                    "start_ticks": None,
                },
            },
        )
        lease = acquire_mkdir_lock(lock_path, timeout=0.0)
        assert lease.release() is True

    # 6. Other-user live PID (PID 1 on POSIX, EPERM) -> fail-closed alive (True).
    if sys.platform in {"darwin", "linux"}:
        assert ml._probe_local_pid(1) is True

    # 7. Mismatched host, machine id, pidns, or time namespace, or a boot that is not
    # provably an earlier boot of this machine (a `boot:<seconds>` fallback) -> unknown
    # (fail closed). Windows compares no boot id (its machine id scopes the probe).
    scope_cases: list[tuple[str, dict[str, object]]] = [
        ("remote-host", {"host": "other-host.example"}),
        ("other-machine", {"machine_id": "f" * 32}),
        ("other-pidns", {"pidns": "pid:[9999999999]"}),
    ]
    if sys.platform != "win32":
        scope_cases.append(("fallback-boot", {"boot_id": "boot:1"}))
    if sys.platform.startswith("linux"):
        scope_cases.append(("other-timens", {"timens": "time:[9999999999]"}))
    for label, overrides in scope_cases:
        record = _dead_owner_record(
            _tok(f"scope-{label}"), lock_name=lock_path.name, owner_overrides=overrides
        )
        _write_owner_record(lock_path, record)
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert _operator_release(lock_path) is True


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
        assert ml._probe_local_pid(bad_pid) is None
        bad_owner = _dead_owner_identity(pid=bad_pid)
        assert ml._probe_owner_liveness(bad_owner) is None

    # Linux /proc/<pid>/stat parser handles spaces and nested parentheses inside (comm).
    tricky_stat = "1234 (my (weird) proc) S " + " ".join(["0"] * 18) + " 500 0 0"
    assert ml._parse_linux_proc_stat(tricky_stat, clk_tck=100, boot_time_s=1000) == (
        True,
        1005.0,
        500,
    )
    zombie_stat = "1234 (defunct (1)) Z " + " ".join(["0"] * 18) + " 500 0 0"
    assert ml._parse_linux_proc_stat(zombie_stat, clk_tck=100, boot_time_s=1000) == (
        False,
        None,
        None,
    )

    # Unsupported OS fails closed (returns None, never False).
    monkeypatch.setattr(sys, "platform", "plan9")
    assert ml._probe_local_pid(os.getpid()) is None
    monkeypatch.undo()

    # Boot ID comparison: +-5s tolerance for boot:<int>, case-insensitive equality for RFC 4122 UUIDs.
    assert ml._boot_ids_match("boot:1700000000", "boot:1700000001") is True
    assert ml._boot_ids_match("boot:1700000000", "boot:1700000005") is True
    assert ml._boot_ids_match("boot:1700000000", "boot:1700000006") is False
    assert (
        ml._boot_ids_match(
            "11111111-2222-3333-4444-555555555555", "11111111-2222-3333-4444-555555555555"
        )
        is True
    )
    assert (
        ml._boot_ids_match(
            "11111111-2222-3333-4444-abcdefabcdef", "11111111-2222-3333-4444-ABCDEFABCDEF"
        )
        is True
    )
    assert (
        ml._boot_ids_match(
            "11111111-2222-3333-4444-555555555555", "aaaaaaaa-2222-3333-4444-555555555555"
        )
        is False
    )
    assert ml._boot_ids_match("boot:1700000000", "11111111-2222-3333-4444-555555555555") is False

    # Missing boot_id or Linux pidns fails closed instead of probing local PIDs.
    lock_path = tmp_path / "strict.lock"
    _write_owner_record(
        lock_path,
        {
            "format": LOCK_FORMAT_VERSION,
            "token": _tok("missing-pidns"),
            "lock_name": lock_path.name,
            "owner": {
                "host": platform.node(),
                "boot_id": ml._local_boot_id(),
                "pidns": None,
                "timens": ml._local_timens() or None,
                "machine_id": ml._local_machine_id(),
                "pid": 2147483647,
                "create_time": 100.0,
                "start_ticks": None,
            },
        },
    )

    def init_pidns(**_kwargs: bool) -> str:
        return "pid:[4026531836]"

    monkeypatch.setattr(ml, "_local_pidns", init_pidns)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert _operator_release(lock_path) is True

    _write_owner_record(
        lock_path,
        {
            "format": LOCK_FORMAT_VERSION,
            "token": _tok("missing-boot"),
            "lock_name": lock_path.name,
            "owner": {
                "host": platform.node(),
                "boot_id": None,
                "pidns": "pid:[4026531836]",
                "timens": ml._local_timens() or None,
                "machine_id": ml._local_machine_id(),
                "pid": 2147483647,
                "create_time": 100.0,
                "start_ticks": None,
            },
        },
    )
    if sys.platform == "win32":
        lease = acquire_mkdir_lock(lock_path, timeout=0.0)
        assert lease.release() is True
    else:
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert _operator_release(lock_path) is True


def test_sidecar_retention_and_scaled_flat_sidecar_pruning(tmp_path: Path) -> None:
    lock_path = tmp_path / "resource.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    dead_tok = ml._new_lock_token()
    _write_owner_record(lock_path, _dead_owner_record(dead_tok, lock_name="resource.lock"))
    old = time.time() - 3600
    os.utime(lock_path, (old, old))

    stage_tok = ml._new_lock_token()
    expired_stage = locktmp / f"stage-{stage_tok}"
    _write_owner_record(expired_stage, _dead_owner_record(stage_tok, lock_name="resource.lock"))
    cleanup_id = ml._new_lock_token()
    expired_cleanup = locktmp / f"clean-{cleanup_id}"
    _write_owner_record(
        expired_cleanup, _dead_owner_record(_tok("cleanuptok"), lock_name="resource.lock")
    )
    unrelated_rel = tmp_path / ".resource.lock.rel-oldrel"
    unrelated_file = _write_owner_record(
        unrelated_rel, _dead_owner_record(_tok("oldrel"), lock_name="resource.lock")
    )
    expired_mtime = time.time() - (ml._SIDECAR_RETENTION_S + 60)
    for sidecar in (expired_stage, expired_cleanup, unrelated_rel):
        os.utime(sidecar, (expired_mtime, expired_mtime))

    external_target = tmp_path / "external_target"
    external_target.mkdir()
    (external_target / "keep.txt").write_text("safe", encoding="utf-8")
    symlink_sidecar = locktmp / f"stage-{ml._new_lock_token()}"
    symlink_sidecar.symlink_to(external_target, target_is_directory=True)

    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:
        assert not expired_stage.exists()
        assert not expired_cleanup.exists()
        # Sibling dirs outside .<name>.locktmp/ are never touched at all.
        assert unrelated_file.is_file()
        assert symlink_sidecar.is_symlink()
        assert (external_target / "keep.txt").read_text(encoding="utf-8") == "safe"
    finally:
        lease.release()

    kept_tok = ml._new_lock_token()
    long_kept = locktmp / f"stage-{kept_tok}"
    _write_owner_record(long_kept, _dead_owner_record(kept_tok, lock_name="resource.lock"))
    os.utime(long_kept, (time.time() - 400, time.time() - 400))
    exp_tok = ml._new_lock_token()
    long_expired = locktmp / f"stage-{exp_tok}"
    _write_owner_record(long_expired, _dead_owner_record(exp_tok, lock_name="resource.lock"))
    os.utime(long_expired, (time.time() - 950, time.time() - 950))

    ml._LAST_PRUNE_MONO.clear()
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
        rec = json.loads(_owner_file(lock_path, lease.token).read_text(encoding="utf-8"))
        assert rec["token"] == lease.token
    finally:
        assert lease.release() is True


def test_pruned_stage_dir_refreshes_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Active waiter refreshes its stage_dir mtime and recovers cleanly if stage_dir vanishes."""
    lock_path = tmp_path / "resource.lock"
    real_prepare = ml._prepare_stage_dir

    vanished_once = False

    def vanish_once(
        path: Path, tok: str, *, fsync: bool = False, deadline: float | None = None
    ) -> tuple[Path, os.stat_result]:
        nonlocal vanished_once
        stage, st = real_prepare(path, tok, fsync=fsync, deadline=deadline)
        if not vanished_once:
            vanished_once = True
            ml._remove_flat_dir(stage)
        return stage, st

    monkeypatch.setattr(ml, "_prepare_stage_dir", vanish_once)
    lease = acquire_mkdir_lock(lock_path, timeout=0.5, poll_interval=0.01)
    monkeypatch.setattr(ml, "_prepare_stage_dir", real_prepare)
    try:
        assert vanished_once is True
        assert _owner_file(lock_path, lease.token).is_file()
    finally:
        assert lease.release() is True

    holder = acquire_mkdir_lock(lock_path, timeout=0.5)
    stage_dirs: list[Path] = []
    refreshed_event = threading.Event()
    real_touch = ml._touch_dir_nofollow

    def track_and_backdate(
        path: Path, tok: str, *, fsync: bool = False, deadline: float | None = None
    ) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok, fsync=fsync, deadline=deadline)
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
        if Path(dst).name.startswith("retire-") and release_attempts < 2:
            release_attempts += 1
            raise PermissionError("simulated WinError 32 on release")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def flaky_rmdir(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> None:
        nonlocal rmdir_attempts
        if Path(path) == lock_path and rmdir_attempts < 2:
            rmdir_attempts += 1
            raise PermissionError("simulated WinError 32 on lock rmdir")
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


def test_local_stale_inspection_race_never_synthesizes_unexpected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A waiter racing across one release and a successor's acquire returns absent, never unexpected."""
    lock_path = tmp_path / "resource.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)

    w1_in_scan = threading.Event()
    h2_active = threading.Event()
    real_read = ml._read_regular_file
    paused = False

    def hooked_read(
        path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
    ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
        nonlocal paused
        if not paused and path.parent == lock_path:
            paused = True
            w1_in_scan.set()
            assert h2_active.wait(timeout=5.0)
        return real_read(path, max_bytes)

    monkeypatch.setattr(ml, "_read_regular_file", hooked_read)
    inspections: list[_LockInspection] = []
    t = threading.Thread(target=lambda: inspections.append(ml._inspect_lock_path(lock_path)))
    t.start()
    assert w1_in_scan.wait(timeout=5.0)

    assert h1.release() is True
    h2 = acquire_mkdir_lock(lock_path, timeout=0.5)
    h2_active.set()
    t.join(timeout=5.0)
    assert not t.is_alive()

    try:
        assert len(inspections) == 1
        # On filesystems that never reuse freed inodes immediately (APFS), the race returns
        # "absent"; on ext4/tmpfs where h2 can immediately reuse h1's freed inode number, the
        # bounded retry reads h2's live record cleanly ("valid", h2.token). Neither may ever
        # report "unexpected" or stale h1.token.
        assert inspections[0].kind in ("absent", "valid")
        if inspections[0].kind == "valid":
            assert inspections[0].token == h2.token
        rec = json.loads(_owner_file(lock_path, h2.token).read_text(encoding="utf-8"))
        assert rec["token"] == h2.token
    finally:
        assert h2.release() is True


def test_lease_release_raises_oserror_on_unreadable_lock_and_owner_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EACCES on lock_path or owner-<token>.json fails closed and raises OSError on release."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        pytest.skip("chmod 000 does not deny root")

    lock_path = tmp_path / "unreadable.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.1)

    if sys.platform != "win32":
        real_listdir = os.listdir

        def deny_lock_listdir(path: Any = ".") -> list[str]:
            if not isinstance(path, int) and Path(path) == lock_path:
                raise PermissionError("simulated EACCES")
            return real_listdir(path)

        monkeypatch.setattr("os.listdir", deny_lock_listdir)
        with pytest.raises(OSError, match="simulated EACCES"):
            lease.release()
        monkeypatch.setattr("os.listdir", real_listdir)

        owner_file = _owner_file(lock_path, lease.token)
        owner_file.chmod(0o000)
        try:
            insp = ml._inspect_lock_path(lock_path)
            assert insp.kind == "io_error"
            with pytest.raises(LockTimeoutError, match="Permission denied") as exc_info:
                acquire_mkdir_lock(lock_path, timeout=0.0)
            assert exc_info.value.holder_state == "unknown"
            with pytest.raises(PermissionError):
                lease.release()
        finally:
            owner_file.chmod(0o644)
            assert lease.release() is True
    else:
        real_read = ml._read_regular_file

        def deny_owner_read(
            path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
        ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
            if path == _owner_file(lock_path, lease.token):
                raise PermissionError("simulated Windows EACCES on owner file")
            return real_read(path, max_bytes)

        monkeypatch.setattr(ml, "_read_regular_file", deny_owner_read)
        try:
            insp = ml._inspect_lock_path(lock_path)
            assert insp.kind == "io_error"
            with pytest.raises(LockTimeoutError, match="simulated Windows EACCES") as exc_info:
                acquire_mkdir_lock(lock_path, timeout=0.0)
            assert exc_info.value.holder_state == "unknown"
            with pytest.raises(OSError, match="simulated Windows EACCES"):
                lease.release()
        finally:
            monkeypatch.setattr(ml, "_read_regular_file", real_read)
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

    def _noop_zero(*_args: Any) -> int:
        return 0

    def _wait_timeout(_handle: int, _ms: int) -> int:
        return 0x0000_0102

    @final
    class _FakeKernel32:
        def __init__(self) -> None:
            self.GetTickCount64 = _FakeFn(lambda: 123_456_000)
            self.OpenProcess = _FakeFn(self._open_process)
            self.WaitForSingleObject = _FakeFn(_wait_timeout)
            self.GetExitCodeProcess = _FakeFn(self._get_exit_code)
            self.GetProcessTimes = _FakeFn(self._get_process_times)
            self.CreateFileW = _FakeFn(_noop_zero)
            self.GetFileInformationByHandle = _FakeFn(_noop_zero)
            self.ReadFile = _FakeFn(_noop_zero)
            self.CloseHandle = _FakeFn(self._close_handle)
            self.FlushFileBuffers = _FakeFn(self._flush_file_buffers)

        def _flush_file_buffers(self, _handle: int) -> int:
            return 1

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
    ml._win_kernel32.cache_clear()
    ml._local_boot_id.cache_clear()
    try:
        # 1. Boot ID uses isolated WinDLL with explicit restype/argtypes.
        boot = ml._local_boot_id()
        assert boot is not None and boot.startswith("boot:")
        assert windll_init_args == [("kernel32", True)]
        assert fake_k32.OpenProcess.restype is ctypes.c_void_p
        assert fake_k32.WaitForSingleObject.argtypes == [ctypes.c_void_p, ctypes.c_uint32]
        assert fake_k32.WaitForSingleObject.restype is ctypes.c_uint32
        assert fake_k32.CreateFileW.restype is ctypes.c_void_p
        assert fake_k32.GetFileInformationByHandle.restype is ctypes.c_int
        assert fake_k32.ReadFile.restype is ctypes.c_int
        assert fake_k32.CloseHandle.argtypes == [ctypes.c_void_p]
        assert fake_k32.GetTickCount64.restype is ctypes.c_uint64
        assert fake_k32.FlushFileBuffers.argtypes == [ctypes.c_void_p]
        assert fake_k32.FlushFileBuffers.restype is ctypes.c_int

        # 2. Active 64-bit handle -> (True, create_time, None) and CloseHandle called.
        info = ml._platform_pid_info(4242)
        assert info is not None
        assert info[0] is True
        assert info[1] is not None and abs(info[1] - 1700000000.5) < 1e-3
        assert info[2] is None
        assert closed_handles == [win_handle]
        assert set_last_error_calls[-1] == 0

        # 3. Non-STILL_ACTIVE exit code -> dead (False, None, None).
        exit_code_box[0] = 0
        assert ml._platform_pid_info(4242) == (False, None, None)
        assert closed_handles[-1] == win_handle

        # 4. ERROR_ACCESS_DENIED (5) -> fail-closed alive (True, None, None).
        open_mode[0] = "access_denied"
        assert ml._platform_pid_info(4242) == (True, None, None)

        # 5. ERROR_INVALID_PARAMETER (87) -> dead (False, None, None).
        open_mode[0] = "invalid_param"
        assert ml._platform_pid_info(4242) == (False, None, None)

        # 6. CloseHandle runs in finally even on exception.
        open_mode[0] = "exit_code_raises"
        before = len(closed_handles)
        with pytest.raises(RuntimeError, match="boom"):
            ml._platform_pid_info(4242)
        assert len(closed_handles) == before + 1
        assert closed_handles[-1] == win_handle
    finally:
        ml._win_kernel32.cache_clear()
        ml._local_boot_id.cache_clear()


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
    monkeypatch.setattr(ml, "_procfs_is_own_pidns", lambda: True)  # a /proc of our own PID ns
    monkeypatch.setattr(Path, "read_text", fake_read_text)
    monkeypatch.setattr(os, "sysconf", _fake_sysconf, raising=False)

    # 1. hidepid=2: ENOENT on /proc/<pid>/stat + EPERM on os.kill -> True (fail-closed alive).
    def kill_eperm(_pid: int, _sig: int) -> None:
        raise PermissionError("EPERM")

    monkeypatch.setattr(os, "kill", kill_eperm)
    assert ml._probe_local_pid(4242) is True

    # 2. ENOENT + os.kill succeeds -> True.
    def kill_ok(_pid: int, _sig: int) -> None:
        return None

    monkeypatch.setattr(os, "kill", kill_ok)
    assert ml._probe_local_pid(4242) is True

    # 3. ENOENT + ESRCH -> False (proven dead).
    def kill_esrch(_pid: int, _sig: int) -> None:
        raise ProcessLookupError("ESRCH")

    monkeypatch.setattr(os, "kill", kill_esrch)
    assert ml._probe_local_pid(4242) is False

    # 4. linux_boot_time_s is NOT cached across calls.
    assert ml._linux_boot_time_s() == 1000
    btime_box[0] = 1005
    assert ml._linux_boot_time_s() == 1005

    # 5. NTP +5s btime shift does not evict live holder with matching start_ticks.
    proc_stat_box[0] = "4242 (daemon) S " + " ".join(["0"] * 18) + " 500 0 0"
    assert ml._probe_local_pid(4242, expected_create_time=1005.0, expected_start_ticks=500) is True
    # A recycled PID (the recorded owner started before the live process) is dead.
    assert ml._probe_local_pid(4242, expected_create_time=1004.0, expected_start_ticks=499) is False
    # A recorded start after the live process started is impossible, so it is unknown.
    assert ml._probe_local_pid(4242, expected_create_time=1010.0, expected_start_ticks=999) is None


def test_release_and_reclaim_monotonicity_under_windows_retry_and_concurrency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows retry re-inspects without evicting successors; concurrent handle releases serialize."""
    lock_path = tmp_path / "mono.lock"
    real_rename = os.rename

    # 1. Windows PermissionError retry on release re-inspects and does NOT evict the successor.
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
        if Path(dst).name.startswith("retire-") and not injected:
            injected = True
            tmp_det = tmp_path / ".mono.lock.ext-swap"
            real_rename(lock_path, tmp_det)
            ml._remove_flat_dir(tmp_det)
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
        json.loads(_only_owner_file(lock_path).read_text(encoding="utf-8"))["token"]
        == h2_box[0].token
    )
    assert h2_box[0].release() is True

    # 2. Windows PermissionError retry on _reclaim_dead_lock re-inspects and does NOT evict the successor.
    _write_owner_record(
        lock_path, _dead_owner_record(_tok("dead-win-retry"), lock_name=lock_path.name)
    )
    dead_snap = ml._inspect_lock_path(lock_path)
    h2_q: list[MkdirLock] = []
    q_injected = False

    def win_retry_race_reclaim(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        nonlocal q_injected
        if Path(dst).name.startswith("retire-") and not q_injected:
            q_injected = True
            tmp_det = tmp_path / ".mono.lock.ext-qswap"
            real_rename(lock_path, tmp_det)
            ml._remove_flat_dir(tmp_det)
            h2_q.append(acquire_mkdir_lock(lock_path, timeout=0.5))
            raise PermissionError("simulated WinError 32 on reclaim")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.rename", win_retry_race_reclaim)
    assert ml._reclaim_dead_lock(lock_path, dead_snap, own_uid=None) == "failed"
    monkeypatch.setattr("os.rename", real_rename)
    monkeypatch.undo()
    assert len(h2_q) == 1
    assert (
        json.loads(_only_owner_file(lock_path).read_text(encoding="utf-8"))["token"]
        == h2_q[0].token
    )
    assert h2_q[0].release() is True

    # 3. Concurrent in-process release() on the same MkdirLock never deletes the successor.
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
        if Path(dst).name.startswith("retire-") and not first_rename_done:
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
        json.loads(_only_owner_file(lock_path).read_text(encoding="utf-8"))["token"]
        == h2_conc[0].token
    )
    assert h2_conc[0].release() is True


def test_post_commit_base_exception_lazy_fs_probe_and_fresh_commit_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uncontended acquire skips fs-clock probe, refreshes mtime, and releases on BaseException."""
    lock_path = tmp_path / "post.lock"
    probe_calls = 0
    real_probe = ml._probe_fs_now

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
    real_prepare = ml._prepare_stage_dir

    def backdated_prepare(
        path: Path, tok: str, *, fsync: bool = False, deadline: float | None = None
    ) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok, fsync=fsync, deadline=deadline)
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

    ml._LAST_PRUNE_MONO.clear()
    monkeypatch.setattr(ml, "_prune_expired_sidecars", interrupt_prune)
    with pytest.raises(KeyboardInterrupt):
        acquire_mkdir_lock(lock_path, timeout=0.5)
    assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []


def test_displaced_release_unexpected_dir_validation_touch_symlink_and_stale_fd_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify displaced release, empty-dir release, symlink touch, stale-fd error order, and validation."""
    # Invalid lock_path names and non-finite / negative timeouts raise ValueError.
    for bad_path in (Path("/"), Path("."), Path(".."), ""):
        with pytest.raises(ValueError, match="invalid lock path name"):
            acquire_mkdir_lock(bad_path, timeout=0.0)
        with pytest.raises(ValueError, match="invalid lock path name"):
            release_mkdir_lock(bad_path, token=_tok("any"))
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
    assert ml._touch_dir_nofollow(sym_dir) is False

    # Already-released MkdirLock.release() on a replacement foreign dir returns False;
    # operator release on a foreign non-empty dir raises OSError; empty dir returns False.
    lock_path = tmp_path / "displaced.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    replacement = tmp_path / "replacement_dir"
    replacement.mkdir()
    foreign_file = replacement / "foreign.txt"
    foreign_file.write_text("keep", encoding="utf-8")
    assert h1.release() is True
    replacement.rename(lock_path)
    assert h1.release() is False
    with pytest.raises(OSError, match="unexpected entry"):
        _operator_release(lock_path)
    (lock_path / "foreign.txt").unlink()
    # An empty directory is unlocked/in-transition: release returns False (never OSError).
    assert release_mkdir_lock(lock_path, token=_tok("any")) is False
    lock_path.rmdir()

    # Path-based read error after lock directory vanishes returns "absent".
    h2 = acquire_mkdir_lock(lock_path, timeout=0.5)
    real_read = ml._read_regular_file

    def detach_and_error(
        path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
    ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
        del path, max_bytes
        monkeypatch.setattr(ml, "_read_regular_file", real_read)
        assert h2.release() is True
        raise OSError(errno.EIO, "simulated EIO on vanished lock")

    monkeypatch.setattr(ml, "_read_regular_file", detach_and_error)
    assert ml._inspect_lock_path(lock_path).kind == "absent"


@pytest.mark.parametrize("reclaim_dead", [True, False])
def test_pruner_preserves_unrelated_dirs_and_independent_live_locks(
    tmp_path: Path, reclaim_dead: bool
) -> None:
    """Pruner never unlinks unrelated sibling dirs, NFS .nfs* files, or independent live locks."""
    lock_path = tmp_path / "data.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    old_mtime = time.time() - 3600.0

    # 1. Aged sibling .data.lock.stage-report/ -> survives completely intact.
    report_dir = tmp_path / ".data.lock.stage-report"
    report_dir.mkdir()
    report_json = report_dir / "owner-report.json"
    report_json.write_text('{"note": "user report"}', encoding="utf-8")
    (report_dir / "payload.txt").write_text("precious payload", encoding="utf-8")
    os.utime(report_dir, (old_mtime, old_mtime))

    # 2. Aged locktmp/stage-<id>/ with valid v1.0 owner file + extra payload.txt -> survives.
    gen_with_extra_tok = ml._new_lock_token()
    hex_with_extra = locktmp / f"stage-{gen_with_extra_tok}"
    extra_rec = _dead_owner_record(gen_with_extra_tok, lock_name="data.lock")
    extra_owner = _write_owner_record(hex_with_extra, extra_rec)
    (hex_with_extra / "payload.txt").write_text("keep me", encoding="utf-8")
    os.utime(hex_with_extra, (old_mtime, old_mtime))

    # 3. NFS silly-rename file inside locktmp -> ignored and preserved.
    nfs_silly = locktmp / ".nfs0000000000abcdef00000001"
    nfs_silly.write_bytes(b"in-use-by-reader")
    os.utime(nfs_silly, (old_mtime, old_mtime))

    # 4. Aged independent sibling live locks -> ALL survive and release cleanly.
    live_rel = acquire_mkdir_lock(tmp_path / ".data.lock.rel-orders", timeout=0.5)
    live_stage_hex = acquire_mkdir_lock(
        tmp_path / ".data.lock.stage-abcdef0123456789abcdef01", timeout=0.5
    )
    live_stale = acquire_mkdir_lock(tmp_path / ".data.lock.stale-orders", timeout=0.5)
    live_cleanup_hex = acquire_mkdir_lock(
        tmp_path / ".data.lock.clean-fedcba9876543210fedcba98", timeout=0.5
    )
    for lp in (
        live_rel.lock_path,
        live_stage_hex.lock_path,
        live_stale.lock_path,
        live_cleanup_hex.lock_path,
    ):
        os.utime(lp, (old_mtime, old_mtime))

    # 5. Empty stage-<id> and clean-<id> inside locktmp are rmdir'd; unknown dir is skipped.
    unknown_dir = locktmp / f"stale-{ml._new_lock_token()}"
    empty_stage = locktmp / f"stage-{ml._new_lock_token()}"
    empty_cleanup = locktmp / f"clean-{ml._new_lock_token()}"
    for d in (unknown_dir, empty_stage, empty_cleanup):
        d.mkdir()
        os.utime(d, (old_mtime, old_mtime))

    try:
        with mkdir_lock(lock_path, timeout=0.5, reclaim_dead=reclaim_dead) as held:
            rec = json.loads(_owner_file(lock_path, held.token).read_text(encoding="utf-8"))
            assert rec["lock_name"] == "data.lock"

        assert report_json.read_text(encoding="utf-8") == '{"note": "user report"}'
        assert (report_dir / "payload.txt").read_text(encoding="utf-8") == "precious payload"
        assert extra_owner.is_file()
        assert (hex_with_extra / "payload.txt").read_text(encoding="utf-8") == "keep me"
        assert nfs_silly.is_file()

        assert unknown_dir.is_dir()
        assert not empty_stage.exists()
        assert not empty_cleanup.exists()

        assert live_rel.lock_path.is_dir()
        assert live_stage_hex.lock_path.is_dir()
        assert live_stale.lock_path.is_dir()
        assert live_cleanup_hex.lock_path.is_dir()
    finally:
        assert live_rel.release() is True
        assert live_stage_hex.release() is True
        assert live_stale.release() is True
        assert live_cleanup_hex.release() is True


def test_interrupted_stage_prune_detaches_first_and_never_publishes_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Interrupted pruning between unlink and rmdir cannot let paused waiter publish empty dir."""
    lock_path = tmp_path / "c2.lock"
    real_prepare = ml._prepare_stage_dir
    real_rmdir = os.rmdir

    captured_stages: list[tuple[Path, str]] = []
    paused_event = threading.Event()
    resume_event = threading.Event()
    leases: list[MkdirLock] = []
    errors: list[BaseException] = []

    def pause_first_stage(
        path: Path, tok: str, *, fsync: bool = False, deadline: float | None = None
    ) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok, fsync=fsync, deadline=deadline)
        captured_stages.append((stage, tok))
        if len(captured_stages) == 1:
            old = time.time() - (ml._SIDECAR_RETENTION_S + 120.0)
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
    assert _owner_file(first_stage, first_tok).is_file()

    # Simulate an interruption between unlink(owner-<tok>.json) and rmdir() during stage pruning.
    interrupted_cleanup_dirs: list[Path] = []

    def fail_cleanup_rmdir(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> None:
        p = Path(path)
        if p.parent == _locktmp(lock_path) and p.name.startswith("clean-"):
            interrupted_cleanup_dirs.append(p)
            raise OSError(errno.EIO, "simulated crash between unlink and rmdir")
        real_rmdir(path, dir_fd=dir_fd)

    monkeypatch.setattr("os.rmdir", fail_cleanup_rmdir)
    ml._prune_expired_sidecars(lock_path, ml._SIDECAR_RETENTION_S, now_s=time.time())
    monkeypatch.setattr("os.rmdir", real_rmdir)

    # Original stage_dir was atomically detached to clean-<id> BEFORE unlinking owner-<tok>.json.
    assert not first_stage.exists()
    assert len(interrupted_cleanup_dirs) == 1
    assert interrupted_cleanup_dirs[0].is_dir()
    assert list(interrupted_cleanup_dirs[0].iterdir()) == []

    # Resume waiter 1: sees ENOENT on first_stage, rebuilds fresh stage, and publishes valid lock.
    resume_event.set()
    t1.join(timeout=5.0)
    assert not t1.is_alive()
    assert not errors
    assert len(leases) == 1
    lease1 = leases[0]
    try:
        assert len(captured_stages) == 2
        assert lease1.token != first_tok
        owner_p = _owner_file(lock_path, lease1.token)
        assert owner_p.is_file()
        rec = json.loads(owner_p.read_text(encoding="utf-8"))
        assert rec["token"] == lease1.token
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
    finally:
        assert lease1.release() is True

    # Also verify a timeout=0 paused waiter whose stage was detached raises LockTimeoutError.
    monkeypatch.setattr(ml, "_prepare_stage_dir", real_prepare)
    captured_zero: list[Path] = []

    def detach_zero_stage(
        path: Path, tok: str, *, fsync: bool = False, deadline: float | None = None
    ) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok, fsync=fsync, deadline=deadline)
        captured_zero.append(stage)
        old = time.time() - (ml._SIDECAR_RETENTION_S + 120.0)
        os.utime(stage, (old, old))
        ml._prune_expired_sidecars(lock_path, ml._SIDECAR_RETENTION_S, now_s=time.time())
        return stage, st

    monkeypatch.setattr(ml, "_prepare_stage_dir", detach_zero_stage)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert not lock_path.exists()
    assert len(captured_zero) == 1 and not captured_zero[0].exists()


def test_linux_dual_unknown_pidns_fails_closed_without_probing_pid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On Linux, both pidns=None fails closed (None) without calling PID probe."""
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
    monkeypatch.setattr(ml, "_local_boot_id", lambda: "11111111-2222-3333-4444-555555555555")

    def no_pidns(**_kwargs: bool) -> None:
        return None

    monkeypatch.setattr(ml, "_local_pidns", no_pidns)
    monkeypatch.setattr(ml, "_probe_local_pid", fail_probe)
    monkeypatch.setattr(os, "kill", fail_kill)

    owner_obj: dict[str, object] = {
        "host": platform.node(),
        "machine_id": ml._local_machine_id(),
        "boot_id": "11111111-2222-3333-4444-555555555555",
        "pidns": None,
        "pid": 2147483647,
        "create_time": 1.0,
    }
    assert ml._probe_owner_liveness(owner_obj) is None
    assert probe_called is False
    assert kill_called is False

    # On non-Linux (e.g. macOS), both pidns=None still proceeds to _probe_local_pid.
    non_linux_probed: list[object] = []

    def _record_probe(pid: object, **_kw: object) -> bool:
        non_linux_probed.append(pid)
        return False

    monkeypatch.setattr(sys, "platform", "darwin")
    owner_obj["machine_id"] = ml._local_machine_id()
    monkeypatch.setattr(ml, "_probe_local_pid", _record_probe)
    assert ml._probe_owner_liveness(owner_obj) is False
    assert non_linux_probed == [2147483647]


def test_interrupt_immediately_after_rename_releases_lock_and_preserves_other_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KeyboardInterrupt immediately after os.rename releases our lock; pre-rename preserves others."""
    lock_path = tmp_path / "c5.lock"
    real_rename = os.rename
    injected = False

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

    retry_lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert retry_lease.release() is True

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
        rec = json.loads(_owner_file(lock_path, other.token).read_text(encoding="utf-8"))
        assert rec["token"] == other.token
        assert not _locktmp(lock_path).exists()
    finally:
        assert other.release() is True


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX named pipes only")
def test_fifo_owner_file_respects_zero_timeout_without_blocking(tmp_path: Path) -> None:
    """Named pipe at lock_path/owner-<tok>.json or locktmp/retire-<id>.json never blocks."""
    mkfifo: Callable[[Path], None] | None = getattr(os, "mkfifo", None)
    if mkfifo is None:
        pytest.skip("POSIX named pipes only")
    lock_path = tmp_path / "fifo.lock"
    lock_path.mkdir()
    fifo_path = _owner_file(lock_path, ml._new_lock_token())
    try:
        mkfifo(fifo_path)
    except OSError as exc:
        if exc.errno in {
            errno.EPERM,
            errno.EOPNOTSUPP,
            getattr(errno, "ENOTSUP", errno.EOPNOTSUPP),
            errno.ENOSYS,
        }:
            pytest.skip(f"filesystem does not support named pipes: {exc}")
        raise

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
        "    raise AssertionError('expected LockTimeoutError on FIFO owner file')\n"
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

    # A FIFO masquerading as retire-<id>.json inside locktmp does not block pruning and is skipped.
    fifo_locktmp = _locktmp(lock_path)
    fifo_locktmp.mkdir()
    fifo_retire = fifo_locktmp / f"retire-{ml._new_lock_token()}.json"
    mkfifo(fifo_retire)
    old = time.time() - (ml._SIDECAR_RETENTION_S + 120.0)
    os.utime(fifo_retire, (old, old))
    t0 = time.monotonic()
    ml._prune_expired_sidecars(lock_path, ml._SIDECAR_RETENTION_S, now_s=time.time())
    assert (time.monotonic() - t0) < 1.5
    assert stat.S_ISFIFO(os.lstat(fifo_retire).st_mode)


def test_relative_lock_path_anchored_across_chdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Relative lock paths anchor at acquisition without resolving final symlinks."""
    sub = tmp_path / "sub"
    sub.mkdir()

    monkeypatch.chdir(tmp_path)
    with mkdir_lock("path.lock", timeout=0.5):
        assert (tmp_path / "path.lock").is_dir()
        os.chdir(sub)
    assert not (tmp_path / "path.lock").exists()
    assert not (sub / "path.lock").exists()

    monkeypatch.chdir(tmp_path)
    lease = acquire_mkdir_lock("split.lock", timeout=0.5)
    assert lease.lock_path.is_absolute()
    assert lease.lock_path == Path(os.getcwd()) / "split.lock"
    os.chdir(sub)
    assert lease.release() is True
    assert not (tmp_path / "split.lock").exists()

    monkeypatch.chdir(tmp_path)
    real_dir = tmp_path / "real_target"
    real_dir.mkdir()
    rel_sym = tmp_path / "lock.lnk"
    rel_sym.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock("lock.lnk", timeout=0.0)
    assert rel_sym.is_symlink()

    for bad_rel in (".", "..", "sub/.", "sub/..", "sub/./", "sub/../"):
        with pytest.raises(ValueError, match="invalid lock path name"):
            acquire_mkdir_lock(bad_rel, timeout=0.0)
        with pytest.raises(ValueError, match="invalid lock path name"):
            release_mkdir_lock(bad_rel, token=_tok("any"))


def test_import_strif_and_mkdir_lock_work_without_ctypes(tmp_path: Path) -> None:
    """Strif imports, core ops, and mkdir_lock all work when ctypes/_ctypes are unavailable."""
    assert ml.__file__ is not None
    tree = ast.parse(Path(ml.__file__).read_text(encoding="utf-8"), filename=ml.__file__)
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


def test_non_self_release_propagates_oserror_on_unwritable_parent_or_erofs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """release_mkdir_lock propagates OSError on unwritable parent/EROFS and preserves lock."""
    geteuid = getattr(os, "geteuid", None)
    if sys.platform != "win32" and (geteuid is None or geteuid() != 0):
        ro_parent = tmp_path / "ro_parent"
        ro_lock = ro_parent / "ro.lock"
        owner_p = _write_owner_record(
            ro_lock, _dead_owner_record(_tok("ro-parent-tok"), lock_name=ro_lock.name)
        )
        ro_lock.chmod(0o555)
        ro_parent.chmod(0o555)
        try:
            with pytest.raises(OSError):
                _operator_release(ro_lock)
            assert owner_p.is_file()
        finally:
            ro_parent.chmod(0o755)
            ro_lock.chmod(0o755)
        assert _operator_release(ro_lock) is True
        assert not ro_lock.exists()

    lock_path = tmp_path / "erofs.lock"
    owner_p = _write_owner_record(
        lock_path, _dead_owner_record(_tok("erofs-tok"), lock_name=lock_path.name)
    )
    real_rename = os.rename

    def fail_retire_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst).name.startswith("retire-"):
            raise OSError(errno.EROFS, "Read-only file system")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", fail_retire_rename)
    with pytest.raises(OSError) as exc_info:
        _operator_release(lock_path)
    monkeypatch.setattr("os.rename", real_rename)
    assert exc_info.value.errno == errno.EROFS
    assert owner_p.is_file()
    assert not _locktmp(lock_path).exists()
    assert _operator_release(lock_path) is True


def _spawn_exited_lock_holder(lock_path: Path) -> tuple[str, int, int]:
    """Acquire `lock_path` in a child subprocess that exits without releasing, returning (token, dev, ino)."""
    script = (
        "import json, os, sys\n"
        "from strif import acquire_mkdir_lock\n"
        "lease = acquire_mkdir_lock(sys.argv[1], timeout=5.0)\n"
        "st = os.lstat(lease.lock_path)\n"
        "print(json.dumps({'token': lease.token, 'dev': st.st_dev, 'ino': st.st_ino}), flush=True)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(lock_path)],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=15.0,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    info = json.loads(proc.stdout.strip())
    return str(info["token"]), int(info["dev"]), int(info["ino"])


def test_delayed_self_release_with_subprocess_cannot_delete_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Delayed owner release paused before retire rename cannot displace a successor."""
    lock_path = tmp_path / "d1.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    assert h1.token is not None

    real_rename = os.rename
    owner_tid: list[int | None] = [None]
    paused = threading.Event()
    resume = threading.Event()
    owner_results: list[bool] = []
    owner_errors: list[BaseException] = []

    def pause_owner_release_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst).name.startswith("retire-") and threading.get_ident() == owner_tid[0]:
            paused.set()
            assert resume.wait(timeout=10.0)
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def run_owner_release() -> None:
        owner_tid[0] = threading.get_ident()
        try:
            owner_results.append(h1.release())
        except BaseException as exc:
            owner_errors.append(exc)

    monkeypatch.setattr("os.rename", pause_owner_release_rename)
    t_owner = threading.Thread(target=run_owner_release)
    t_owner.start()
    h2: MkdirLock | None = None
    try:
        assert paused.wait(timeout=5.0)

        # A real subprocess releases the exact same token.
        sub_script = (
            "import sys\n"
            "from pathlib import Path\n"
            "from strif.mkdir_locking import _release_checked\n"
            "ok = _release_checked(Path(sys.argv[1]), token=sys.argv[2])\n"
            "assert ok is True, f'expected True, got {ok}'\n"
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                sub_script,
                str(lock_path),
                h1.token,
            ],
            env=_subproc_env(),
            capture_output=True,
            text=True,
            timeout=15.0,
        )
        assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"

        # Acquire a new live successor handle h2 at lock_path.
        h2 = acquire_mkdir_lock(lock_path, timeout=0.0)
        assert h2.token != h1.token

        # Resume owner's delayed release: MUST return False and leave h2 intact!
        resume.set()
        t_owner.join(timeout=5.0)
        assert not t_owner.is_alive()
        assert not owner_errors
        assert owner_results == [False]

        assert lock_path.is_dir()
        rec = json.loads(_owner_file(lock_path, h2.token).read_text(encoding="utf-8"))
        assert rec["token"] == h2.token
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert h2.release() is True
        h2 = None
    finally:
        resume.set()
        t_owner.join(timeout=5.0)
        monkeypatch.setattr("os.rename", real_rename)
        if h2 is not None:
            h2.release()


def test_mixed_case_volume_lock_name_alias_interoperates(tmp_path: Path) -> None:
    """On case-insensitive volumes, uppercase and lowercase lock path spellings interoperate."""
    probe_lo = tmp_path / "case_probe_lo"
    probe_lo.write_text("x", encoding="utf-8")
    is_case_insensitive = (tmp_path / "CASE_PROBE_LO").exists()
    probe_lo.unlink()
    if not is_case_insensitive:
        pytest.skip("requires a case-insensitive filesystem")

    lower_lock = tmp_path / "record.lock"
    upper_lock = tmp_path / "RECORD.LOCK"
    lease = acquire_mkdir_lock(lower_lock, timeout=0.5)
    try:
        insp = ml._inspect_lock_path(upper_lock)
        assert insp.kind == "valid"
        assert insp.token == lease.token
        with pytest.raises(LockTimeoutError) as exc_info:
            acquire_mkdir_lock(upper_lock, timeout=0.0)
        assert exc_info.value.holder_token == lease.token
    finally:
        assert lease.release() is True

    dead_tok, _dev, _ino = _spawn_exited_lock_holder(lower_lock)
    assert dead_tok
    reclaimed = acquire_mkdir_lock(upper_lock, timeout=0.0)
    assert reclaimed.release() is True
    assert list(tmp_path.iterdir()) == []


def test_locktmp_name_max_component_boundary(tmp_path: Path) -> None:
    """.<name>.locktmp adds only 9 bytes; 245/246-byte names work end-to-end, 247 fails at acquire."""
    sample_tok = ml._new_lock_token()
    for entry_name in (
        f"{LOCK_OWNER_FILE_PREFIX}{sample_tok}.json",
        f"stage-{sample_tok}",
        f"retire-{sample_tok}.json",
        f"clean-{sample_tok}",
    ):
        assert len(entry_name.encode("utf-8")) <= 60

    pathconf = getattr(os, "pathconf", None)
    if pathconf is None:
        pytest.skip("os.pathconf unavailable on this platform")
    try:
        name_max = int(pathconf(tmp_path, "PC_NAME_MAX"))
    except (OSError, ValueError):
        pytest.skip("PC_NAME_MAX unavailable for tmp_path")
    if name_max < 64 or len(str(tmp_path)) + name_max + 96 > 3500:
        pytest.skip(f"PC_NAME_MAX={name_max} unsuitable for component boundary probe")

    overhead = len(".") + len(ml._LOCKTMP_SUFFIX)  # 9 bytes
    assert overhead == 9
    max_lock_bytes = name_max - overhead  # 246 on NAME_MAX=255

    for length in (max_lock_bytes - 1, max_lock_bytes):
        sub = tmp_path / f"len_{length}"
        sub.mkdir()
        name = "a" * length
        lock_path = sub / name
        assert len(_locktmp(lock_path).name.encode("utf-8")) <= name_max

        # 1. Split acquire + self release.
        lease = acquire_mkdir_lock(lock_path, timeout=0.5)
        assert lock_path.is_dir()
        assert lease.release() is True
        assert list(sub.iterdir()) == []

        # 2. Context manager acquire + release.
        with mkdir_lock(lock_path, timeout=0.5):
            assert lock_path.is_dir()
        assert list(sub.iterdir()) == []

        # 3. Cross-process / non-self release.
        tok, _dev, _ino = _spawn_exited_lock_holder(lock_path)
        assert release_mkdir_lock(lock_path, token=tok) is True
        assert list(sub.iterdir()) == []

        # 4. Dead-owner quarantine + re-acquire.
        _spawn_exited_lock_holder(lock_path)
        reclaimed = acquire_mkdir_lock(lock_path, timeout=0.5)
        assert reclaimed.release() is True

    # Exceeding NAME_MAX - 9 (247 bytes on NAME_MAX=255) fails immediately at acquire with ENAMETOOLONG.
    too_long_sub = tmp_path / "too_long"
    too_long_sub.mkdir()
    too_long_lock = too_long_sub / ("b" * (max_lock_bytes + 1))
    with pytest.raises(OSError) as exc_info:
        acquire_mkdir_lock(too_long_lock, timeout=0.5)
    assert exc_info.value.errno == errno.ENAMETOOLONG
    assert list(too_long_sub.iterdir()) == []

    with pytest.raises(OSError) as cm_exc:
        with mkdir_lock(too_long_lock, timeout=0.5):
            pass
    assert cm_exc.value.errno == errno.ENAMETOOLONG
    assert list(too_long_sub.iterdir()) == []


def test_ambiguous_post_rename_eio_reconciles_and_preserves_other_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Post-rename EIO releases committed orphan; pre-rename EIO preserves existing holder."""
    lock_path = tmp_path / "d5.lock"
    real_rename = os.rename
    injected = False

    # 1. Post-rename EIO: stage->lock commits, then raises EIO -> lock MUST be cleaned up, retry succeeds.
    def rename_then_eio(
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
            raise OSError(errno.EIO, "Input/output error after rename commit")

    monkeypatch.setattr("os.rename", rename_then_eio)
    with pytest.raises(OSError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.5)
    monkeypatch.setattr("os.rename", real_rename)
    assert exc_info.value.errno == errno.EIO
    assert injected is True
    assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []

    retry = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert retry.release() is True

    # 2. Pre-rename EIO against a live different holder -> EIO propagates, other holder untouched.
    other = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:

        def eio_before_rename(
            src: os.PathLike[str] | str,
            dst: os.PathLike[str] | str,
            *,
            src_dir_fd: int | None = None,
            dst_dir_fd: int | None = None,
        ) -> None:
            if Path(dst) == lock_path:
                raise OSError(errno.EIO, "Input/output error before rename")
            real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

        monkeypatch.setattr("os.rename", eio_before_rename)
        with pytest.raises(OSError) as pre_exc:
            acquire_mkdir_lock(lock_path, timeout=0.5)
        monkeypatch.setattr("os.rename", real_rename)
        assert pre_exc.value.errno == errno.EIO
        assert lock_path.is_dir()
        rec = json.loads(_owner_file(lock_path, other.token).read_text(encoding="utf-8"))
        assert rec["token"] == other.token
        assert not _locktmp(lock_path).exists()
    finally:
        assert other.release() is True


@pytest.mark.parametrize("reclaim_dead", [False, True])
def test_pruner_preserves_unrelated_entries_and_accepts_optional_lock_name(
    tmp_path: Path, reclaim_dead: bool
) -> None:
    """
    Pruner never deletes non-protocol names or foreign JSON, while valid protocol sidecars
    missing or differing in informational `lock_name` (Review Q11) are pruned once expired.
    """
    lock_path = tmp_path / "data.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    old_mtime = time.time() - 3600.0

    # 1. Sibling outside .locktmp/: intact.
    sibling_report = tmp_path / ".data.lock.stage-report"
    sibling_tok = ml._new_lock_token()
    sibling_payload: dict[str, object] = {
        "format": LOCK_FORMAT_VERSION,
        "token": sibling_tok,
        "owner": {"host": "local", "pid": os.getpid()},
    }
    sibling_file = _write_owner_record(sibling_report, sibling_payload)
    os.utime(sibling_report, (old_mtime, old_mtime))

    # 2. Non-generated name inside locktmp -> intact.
    inner_report = locktmp / "stage-report"
    inner_file = _write_owner_record(inner_report, sibling_payload)
    os.utime(inner_report, (old_mtime, old_mtime))

    # 3. Generated stage-<id>/ with non-lock foreign JSON inside locktmp -> intact.
    foreign_tok = ml._new_lock_token()
    foreign_stage = locktmp / f"stage-{foreign_tok}"
    foreign_stage_file = _write_owner_record(
        foreign_stage,
        {"not_a_lock": True},
        filename=f"{LOCK_OWNER_FILE_PREFIX}{foreign_tok}.json",
    )
    os.utime(foreign_stage, (old_mtime, old_mtime))

    # 4. Generated stage-<id>/ and retire-<id>.json missing/differing in informational lock_name -> pruned!
    missing_name_tok = ml._new_lock_token()
    missing_name_stage = locktmp / f"stage-{missing_name_tok}"
    missing_stage_file = _write_owner_record(
        missing_name_stage,
        {
            "format": LOCK_FORMAT_VERSION,
            "token": missing_name_tok,
            "owner": {"host": "local", "pid": os.getpid()},
        },
    )
    os.utime(missing_name_stage, (old_mtime, old_mtime))

    wrong_name_tok = ml._new_lock_token()
    wrong_retire = locktmp / f"retire-{ml._new_lock_token()}.json"
    wrong_retire.write_text(
        json.dumps(
            {
                "format": LOCK_FORMAT_VERSION,
                "lock_name": "other.lock",
                "token": wrong_name_tok,
                "owner": {"host": "local", "pid": os.getpid()},
            }
        ),
        encoding="utf-8",
    )
    os.utime(wrong_retire, (old_mtime, old_mtime))

    with mkdir_lock(lock_path, timeout=0.5, reclaim_dead=reclaim_dead):
        assert lock_path.is_dir()

    # Prune with future `now_s` so POSIX `max(mtime, ctime)` ages past retention for retire files.
    ml._prune_expired_sidecars(lock_path, 300.0, now_s=time.time() + 1000.0)

    for preserved_file in (sibling_file, inner_file, foreign_stage_file):
        assert preserved_file.is_file()
    assert not missing_stage_file.exists()
    assert not wrong_retire.exists()

    # 5. Cleanup re-verification (_remove_verified_cleanup_dir) refuses foreign JSON, cleans valid records.
    clean_bad_tok = ml._new_lock_token()
    clean_bad = locktmp / f"clean-{clean_bad_tok}"
    clean_bad_file = _write_owner_record(
        clean_bad,
        {"not_a_lock": True},
        filename=f"{LOCK_OWNER_FILE_PREFIX}{clean_bad_tok}.json",
    )
    assert ml._remove_verified_cleanup_dir(clean_bad, suffix_token=clean_bad_tok) is False
    assert clean_bad_file.is_file()


def test_release_propagates_eio_from_live_path_check_and_recovers_on_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EIO from os.lstat inside live-path verification propagates instead of returning False."""
    lock_path = tmp_path / "e2.lock"
    tok, _dev, orig_ino = _spawn_exited_lock_holder(lock_path)
    real_lstat = os.lstat
    lstat_calls = [0]

    def eio_on_second_lstat(
        p: os.PathLike[str] | str, *, dir_fd: int | None = None
    ) -> os.stat_result:
        if Path(p) == lock_path:
            lstat_calls[0] += 1
            if lstat_calls[0] == 2:
                raise OSError(errno.EIO, "simulated EIO on live-path lstat")
        return real_lstat(p, dir_fd=dir_fd)

    monkeypatch.setattr("os.lstat", eio_on_second_lstat)
    with pytest.raises(OSError) as exc_info:
        release_mkdir_lock(lock_path, token=tok)
    monkeypatch.setattr("os.lstat", real_lstat)
    assert exc_info.value.errno == errno.EIO

    assert lock_path.is_dir()
    assert os.lstat(lock_path).st_ino == orig_ino
    assert json.loads(_owner_file(lock_path, tok).read_text(encoding="utf-8"))["token"] == tok
    assert not _locktmp(lock_path).exists()

    assert release_mkdir_lock(lock_path, token=tok) is True
    assert list(tmp_path.iterdir()) == []


def test_readme_read_modify_write_example_preserves_state_on_read_io_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The README lock example keeps existing state: read errors propagate, fields survive."""
    readme_text = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    marker = "# Portable cross-process lock paired with atomic writes:"
    split_marker = "# Split acquire/release"
    assert marker in readme_text and split_marker in readme_text
    block_start = readme_text.rindex("```python\n", 0, readme_text.index(marker))
    block_end = readme_text.index("```\n", readme_text.index(split_marker))
    snippet = readme_text[block_start + len("```python\n") : block_end]
    assert "exists()" not in snippet, "README example must use except FileNotFoundError"

    monkeypatch.chdir(tmp_path)
    index_path = tmp_path / "state" / "index.json"
    index_path.parent.mkdir(parents=True)
    initial_bytes = b'{"count": 41, "preserved": true}'
    index_path.write_bytes(initial_bytes)

    real_read_text = Path.read_text
    for fail_on_read in (1, 2):
        for err in (
            OSError(errno.EIO, "simulated EIO reading state"),
            PermissionError(errno.EACCES, "simulated EACCES reading state"),
        ):
            reads: list[int] = []

            def fail_read(
                self: Path,
                *args: Any,
                _err: BaseException = err,
                _nth: int = fail_on_read,
                _reads: list[int] = reads,
                **kwargs: Any,
            ) -> str:
                if self.resolve() == index_path.resolve():
                    _reads.append(1)
                    if len(_reads) == _nth:
                        raise _err
                return real_read_text(self, *args, **kwargs)

            index_path.write_bytes(initial_bytes)
            monkeypatch.setattr(Path, "read_text", fail_read)
            with pytest.raises(OSError):
                exec(compile(snippet, "README.md", "exec"), {})
            monkeypatch.setattr(Path, "read_text", real_read_text)
            assert len(reads) == fail_on_read
            expected = {"count": 41 + fail_on_read - 1, "preserved": True}
            assert json.loads(index_path.read_text(encoding="utf-8")) == expected
            assert sorted(p.name for p in index_path.parent.iterdir()) == ["index.json"]

    # The whole block, run against existing state, keeps unrelated fields in both halves.
    index_path.write_bytes(initial_bytes)
    exec(compile(snippet, "README.md", "exec"), {})
    assert json.loads(index_path.read_text(encoding="utf-8")) == {"count": 43, "preserved": True}
    assert sorted(p.name for p in index_path.parent.iterdir()) == ["index.json"]


def test_format_version_minor_compatibility_and_major_fail_closed(tmp_path: Path) -> None:
    """Spec v1.0 compatibility: mkdir_lock/v1.1 interoperates; mkdir_lock/v2.0 and missing format fail closed."""
    # 1. Minor upgrade mkdir_lock/v1.1 with additive top-level & owner fields interoperates.
    v11_lock = tmp_path / "v11.lock"
    v11_locktmp = _locktmp(v11_lock)
    v11_locktmp.mkdir()
    v11_tok = ml._new_lock_token()
    v11_owner = {**_dead_owner_identity(), "future_owner_tag": "v1.1-extra"}
    v11_rec: dict[str, object] = {
        "format": "mkdir_lock/v1.1",
        "future_note": "ok",
        "lock_name": "v11.lock",
        "token": v11_tok,
        "owner": v11_owner,
    }
    _write_owner_record(v11_lock, v11_rec)
    insp11 = ml._inspect_lock_path(v11_lock)
    assert insp11.kind == "valid"
    assert insp11.owner is not None
    assert ml._probe_owner_liveness(insp11.owner) is False

    # Expired v1.1 stage sidecar is recognized and pruned cleanly.
    aged = time.time() - 400.0
    v11_old_tok = ml._new_lock_token()
    v11_old_stage = v11_locktmp / f"stage-{v11_old_tok}"
    _write_owner_record(v11_old_stage, dict(v11_rec, token=v11_old_tok))
    os.utime(v11_old_stage, (aged, aged))

    lease11 = acquire_mkdir_lock(v11_lock, timeout=0.5, reclaim_dead=True)
    try:
        assert not v11_old_stage.exists()
        assert not v11_locktmp.exists()
    finally:
        assert lease11.release() is True

    # 2. Major upgrade mkdir_lock/v2.0 fails closed everywhere and surfaces 'mkdir_lock/v2.0'.
    v20_lock = tmp_path / "v20.lock"
    v20_locktmp = _locktmp(v20_lock)
    v20_locktmp.mkdir()
    v20_tok = ml._new_lock_token()
    v20_owner = _dead_owner_identity()
    v20_rec: dict[str, object] = {
        "format": "mkdir_lock/v2.0",
        "lock_name": "v20.lock",
        "token": v20_tok,
        "owner": v20_owner,
    }
    v20_file = _write_owner_record(v20_lock, v20_rec)
    insp20 = ml._inspect_lock_path(v20_lock)
    assert insp20.kind == "unexpected"
    assert "mkdir_lock/v2.0" in insp20.detail
    assert ml._parse_format_version(v20_rec["format"]) == (2, 0)

    with pytest.raises(LockTimeoutError, match="mkdir_lock/v2.0"):
        acquire_mkdir_lock(v20_lock, timeout=0.0, reclaim_dead=True)
    assert v20_file.is_file()

    # Incompatible v2.0 sidecars are never pruned.
    v20_stage_tok = ml._new_lock_token()
    v20_stage = v20_locktmp / f"stage-{v20_stage_tok}"
    v20_stage_file = _write_owner_record(v20_stage, dict(v20_rec, token=v20_stage_tok))
    os.utime(v20_stage, (aged, aged))
    v20_clean = v20_locktmp / f"clean-{ml._new_lock_token()}"
    v20_clean_file = _write_owner_record(v20_clean, v20_rec)
    os.utime(v20_clean, (aged, aged))
    v20_retire = v20_locktmp / f"retire-{ml._new_lock_token()}.json"
    v20_retire.write_text(json.dumps(v20_rec), encoding="utf-8")
    os.utime(v20_retire, (aged, aged))

    ml._prune_expired_sidecars(v20_lock, ml._SIDECAR_RETENTION_S, now_s=time.time() + 1000.0)
    assert v20_stage_file.is_file()
    assert v20_clean_file.is_file()
    assert v20_retire.is_file()

    # 3. Missing "format" (e.g. bare {"version": 1, ...}) also fails closed everywhere.
    bare_lock = tmp_path / "bare.lock"
    _write_owner_record(
        bare_lock,
        {
            "version": 1,
            "lock_name": "bare.lock",
            "token": ml._new_lock_token(),
            "owner": _dead_owner_identity(),
        },
    )
    assert ml._inspect_lock_path(bare_lock).kind == "unexpected"
    with pytest.raises(LockTimeoutError, match="lock format"):
        acquire_mkdir_lock(bare_lock, timeout=0.0, reclaim_dead=True)


def test_locktmp_ephemeral_lifecycle_symlink_refusal_and_timestamped_base36_tokens(
    tmp_path: Path,
) -> None:
    """Verify ephemeral .<name>.locktmp/ lifecycle, symlink/file refusal, and timestamped base36 IDs."""
    lock_path = tmp_path / "ephem.lock"
    locktmp = _locktmp(lock_path)

    assert list(tmp_path.iterdir()) == []
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    assert h1.token is not None
    assert ml._GENERATED_TOKEN_RE.fullmatch(h1.token) is not None
    assert list(tmp_path.iterdir()) == [lock_path]
    assert not locktmp.exists()
    assert h1.release() is True
    assert list(tmp_path.iterdir()) == []

    t1 = ml._new_lock_token()
    time.sleep(0.002)
    t2 = ml._new_lock_token()
    assert ml._GENERATED_TOKEN_RE.fullmatch(t1) is not None
    assert ml._GENERATED_TOKEN_RE.fullmatch(t2) is not None
    assert t1 < t2

    victim = tmp_path / "victim_dir"
    victim.mkdir()
    sentinel = victim / "precious.txt"
    sentinel.write_text("keep", encoding="utf-8")
    locktmp.symlink_to(victim, target_is_directory=True)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(lock_path, timeout=0.5)
    assert locktmp.is_symlink()
    assert sentinel.read_text(encoding="utf-8") == "keep"

    _write_owner_record(lock_path, _dead_owner_record(ml._new_lock_token(), lock_name="ephem.lock"))
    with pytest.raises(NotADirectoryError):
        _operator_release(lock_path)
    assert locktmp.is_symlink()
    assert sentinel.read_text(encoding="utf-8") == "keep"
    locktmp.unlink()
    assert _operator_release(lock_path) is True

    locktmp.write_text("not a dir", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(lock_path, timeout=0.5)
    assert locktmp.read_text(encoding="utf-8") == "not a dir"
    locktmp.unlink()


def test_locktmp_concurrent_rmdir_race_live_stress_and_fault_injection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live 2-thread poll_interval=0.0 stress + injected EINVAL/ESTALE/ENOENT retries."""
    lock_path = tmp_path / "stress.lock"
    iterations = 500
    errors: list[BaseException] = []
    completed = [0, 0]
    err_guard = threading.Lock()

    def worker(idx: int) -> None:
        try:
            for _ in range(iterations):
                # Opt out of fsync so 1,000 iterations hammer the .locktmp rmdir race
                # at full speed rather than measuring NTFS FlushFileBuffers latency.
                with mkdir_lock(lock_path, timeout=15.0, poll_interval=0.0, fsync=False):
                    completed[idx] += 1
        except BaseException as exc:
            with err_guard:
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30.0)
        assert not t.is_alive()
    assert not errors, f"concurrent locktmp race raised: {errors!r}"
    assert completed == [iterations, iterations]
    assert list(tmp_path.iterdir()) == []

    # Deterministic real-rmdir race right after _ensure_locktmp_dir during acquire & release.
    hammer_lock = tmp_path / "hammer.lock"
    real_ensure = ml._ensure_locktmp_dir
    rmdir_injected = [0]

    def rmdir_after_ensure(lp: Path, *, deadline: float | None = None) -> Path:
        lt = real_ensure(lp, deadline=deadline)
        if lp == hammer_lock and rmdir_injected[0] < 3:
            rmdir_injected[0] += 1
            ml._try_remove_empty_locktmp(hammer_lock)
        return lt

    monkeypatch.setattr(ml, "_ensure_locktmp_dir", rmdir_after_ensure)
    det_lease = acquire_mkdir_lock(hammer_lock, timeout=5.0, poll_interval=0.0)
    assert rmdir_injected[0] == 3
    rmdir_injected[0] = 0
    assert det_lease.release() is True
    assert rmdir_injected[0] == 3
    monkeypatch.setattr(ml, "_ensure_locktmp_dir", real_ensure)
    assert list(tmp_path.iterdir()) == []

    # Concurrent background _try_remove_empty_locktmp thread during repeated acquire + release.
    stop_hammer = threading.Event()
    hammer_errors: list[BaseException] = []

    def rmdir_hammer() -> None:
        try:
            while not stop_hammer.is_set():
                ml._try_remove_empty_locktmp(hammer_lock)
                time.sleep(0.0005)
        except BaseException as exc:
            hammer_errors.append(exc)

    th = threading.Thread(target=rmdir_hammer)
    th.start()
    try:
        for _ in range(150):
            lease = acquire_mkdir_lock(hammer_lock, timeout=5.0, poll_interval=0.0, fsync=False)
            assert lease.release() is True
    finally:
        stop_hammer.set()
        th.join(timeout=5.0)
    assert not th.is_alive()
    assert not hammer_errors
    assert list(tmp_path.iterdir()) == []

    # Deterministic fault injection for EINVAL (macOS APFS), ESTALE (NFS), and ENOENT across
    # _prepare_stage_dir, _retire_lock, and _probe_fs_now.
    fault_lock = tmp_path / "fault.lock"
    fault_locktmp = _locktmp(fault_lock)
    real_mkdir = os.mkdir
    real_rename = os.rename
    real_create = ml._create_empty_exclusive_file

    for err_no in (errno.EINVAL, errno.ESTALE, errno.ENOENT):
        mkdir_hits = [0]

        def flaky_stage_mkdir(
            path: os.PathLike[str] | str,
            mode: int = 0o777,
            *,
            dir_fd: int | None = None,
            _err_no: int = err_no,
            _hits: list[int] = mkdir_hits,
        ) -> None:
            p = Path(path)
            if p.parent == fault_locktmp and p.name.startswith("stage-") and _hits[0] < 2:
                _hits[0] += 1
                raise OSError(_err_no, f"simulated concurrent rmdir ({_err_no})")
            real_mkdir(path, mode, dir_fd=dir_fd)

        monkeypatch.setattr("os.mkdir", flaky_stage_mkdir)
        stage_tok = ml._new_lock_token()
        stage_dir, _st = ml._prepare_stage_dir(fault_lock, stage_tok)
        monkeypatch.setattr("os.mkdir", real_mkdir)
        assert mkdir_hits[0] == 2
        assert _owner_file(stage_dir, stage_tok).is_file()
        ml._remove_flat_dir(stage_dir)
        ml._try_remove_empty_locktmp(fault_lock)

        # Injected EINVAL/ESTALE/ENOENT on retire rename while owner file is still present retries!
        rel_lease = acquire_mkdir_lock(fault_lock, timeout=5.0)
        rename_hits = [0]

        def flaky_retire_rename(
            src: os.PathLike[str] | str,
            dst: os.PathLike[str] | str,
            *,
            src_dir_fd: int | None = None,
            dst_dir_fd: int | None = None,
            _err_no: int = err_no,
            _hits: list[int] = rename_hits,
        ) -> None:
            if Path(dst).name.startswith("retire-") and _hits[0] < 2:
                _hits[0] += 1
                raise OSError(_err_no, f"simulated vanish on retire ({_err_no})")
            real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

        monkeypatch.setattr("os.rename", flaky_retire_rename)
        assert rel_lease.release() is True
        monkeypatch.setattr("os.rename", real_rename)
        assert rename_hits[0] == 2
        assert not fault_lock.exists()
        assert not fault_locktmp.exists()

        probe_hits = [0]

        def flaky_probe_create(
            path: Path,
            *,
            _err_no: int = err_no,
            _hits: list[int] = probe_hits,
        ) -> None:
            if path.parent == fault_locktmp and _hits[0] < 2:
                _hits[0] += 1
                raise OSError(_err_no, f"simulated concurrent rmdir on probe ({_err_no})")
            real_create(path)

        monkeypatch.setattr(ml, "_create_empty_exclusive_file", flaky_probe_create)
        ts = ml._probe_fs_now(fault_lock)
        monkeypatch.setattr(ml, "_create_empty_exclusive_file", real_create)
        assert probe_hits[0] == 2
        assert ts > 0
        assert not fault_locktmp.exists()


@pytest.mark.parametrize("inspect_errno", [errno.ESTALE, errno.EIO])
def test_lost_nfs_rename_reply_with_inspect_estale_or_eio_reconciles_committed_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, inspect_errno: int
) -> None:
    """Lost NFSv3 RENAME (FileNotFoundError) + transient ESTALE/EIO during recovery releases orphan lock."""
    lock_path = tmp_path / "nfs_err.lock"
    real_rename = os.rename
    real_inspect = ml._inspect_lock_path
    dropped_once = False
    inspect_failed_once = False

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

    def fail_recovery_inspect(
        path: Path, *, raise_on_error: bool = False, target_token: str | None = None
    ) -> _LockInspection:
        nonlocal inspect_failed_once
        if path == lock_path and dropped_once and not inspect_failed_once:
            inspect_failed_once = True
            assert raise_on_error is True, (
                "lost-reply recovery must inspect with raise_on_error=True"
            )
            raise OSError(
                inspect_errno, "simulated transient inspect failure after lost rename reply"
            )
        return real_inspect(path, raise_on_error=raise_on_error, target_token=target_token)

    monkeypatch.setattr("os.rename", drop_first_reply)
    monkeypatch.setattr(ml, "_inspect_lock_path", fail_recovery_inspect)
    with pytest.raises(OSError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.5)
    monkeypatch.setattr(ml, "_inspect_lock_path", real_inspect)
    monkeypatch.setattr("os.rename", real_rename)

    assert exc_info.value.errno == inspect_errno
    assert dropped_once is True
    assert inspect_failed_once is True
    # Outer BaseException cleanup MUST have reconciled and released the committed orphan lock!
    assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []

    retry = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert retry.release() is True


@pytest.mark.parametrize("fault_errno", [errno.EIO, errno.ESTALE])
@pytest.mark.parametrize("fault_point", ["open", "read"])
@pytest.mark.parametrize("timeout", [0.0, 0.5])
def test_lost_rename_owner_file_io_errors_reconcile_and_preserve_other_holder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault_errno: int,
    fault_point: str,
    timeout: float,
) -> None:
    """EIO/ESTALE on owner-<token>.json open/read during lost-rename recovery reconciles orphan lock."""
    # Part 1 (POSIX open/read path): inject EIO/ESTALE directly at os.open(owner_path) or os.read().
    if sys.platform != "win32":
        lock_path = tmp_path / "g1_posix.lock"
        real_rename = os.rename
        real_open = os.open
        real_read = os.read
        dropped_once = False
        fault_injected = False
        target_rec_fd: list[int | None] = [None]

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
                raise FileNotFoundError("simulated lost NFSv3 RENAME reply")

        def hooked_open(
            path: os.PathLike[str] | str,
            flags: int,
            mode: int = 0o777,
            *,
            dir_fd: int | None = None,
        ) -> int:
            nonlocal fault_injected
            p = Path(path)
            if (
                dropped_once
                and not fault_injected
                and p.parent == lock_path
                and p.name.startswith(LOCK_OWNER_FILE_PREFIX)
            ):
                if fault_point == "open":
                    fault_injected = True
                    raise OSError(fault_errno, f"simulated {fault_errno} on owner file open")
                fd = real_open(path, flags, mode, dir_fd=dir_fd)
                target_rec_fd[0] = fd
                return fd
            return real_open(path, flags, mode, dir_fd=dir_fd)

        def hooked_read(fd: int, n: int) -> bytes:
            nonlocal fault_injected
            if (
                fault_point == "read"
                and dropped_once
                and not fault_injected
                and target_rec_fd[0] == fd
            ):
                fault_injected = True
                target_rec_fd[0] = None
                raise OSError(fault_errno, f"simulated {fault_errno} on owner file read")
            return real_read(fd, n)

        monkeypatch.setattr("os.rename", drop_first_reply)
        monkeypatch.setattr("os.open", hooked_open)
        monkeypatch.setattr("os.read", hooked_read)
        with pytest.raises(OSError) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=timeout)
        monkeypatch.setattr("os.read", real_read)
        monkeypatch.setattr("os.open", real_open)
        monkeypatch.setattr("os.rename", real_rename)

        assert exc_info.value.errno == fault_errno
        assert dropped_once is True
        assert fault_injected is True
        assert not lock_path.exists()
        assert list(tmp_path.iterdir()) == []

        retry = acquire_mkdir_lock(lock_path, timeout=0.0)
        assert retry.release() is True

        # Different-owner control: live holder owns lock_path while our stage disappears + recovery hits EIO/ESTALE.
        other = acquire_mkdir_lock(lock_path, timeout=0.5)
        try:
            ctrl_dropped = False
            ctrl_injected = False
            ctrl_rec_fd: list[int | None] = [None]

            def vanish_stage_and_fail(
                src: os.PathLike[str] | str,
                dst: os.PathLike[str] | str,
                *,
                src_dir_fd: int | None = None,
                dst_dir_fd: int | None = None,
            ) -> None:
                nonlocal ctrl_dropped
                if Path(dst) == lock_path and not ctrl_dropped:
                    ctrl_dropped = True
                    ml._remove_flat_dir(Path(src))
                    raise FileNotFoundError("simulated pruned stage dir")
                real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

            def ctrl_open(
                path: os.PathLike[str] | str,
                flags: int,
                mode: int = 0o777,
                *,
                dir_fd: int | None = None,
            ) -> int:
                nonlocal ctrl_injected
                p = Path(path)
                if (
                    ctrl_dropped
                    and not ctrl_injected
                    and p.parent == lock_path
                    and p.name.startswith(LOCK_OWNER_FILE_PREFIX)
                ):
                    if fault_point == "open":
                        ctrl_injected = True
                        raise OSError(fault_errno, f"simulated {fault_errno} on other holder open")
                    fd = real_open(path, flags, mode, dir_fd=dir_fd)
                    ctrl_rec_fd[0] = fd
                    return fd
                return real_open(path, flags, mode, dir_fd=dir_fd)

            def ctrl_read(fd: int, n: int) -> bytes:
                nonlocal ctrl_injected
                if (
                    fault_point == "read"
                    and ctrl_dropped
                    and not ctrl_injected
                    and ctrl_rec_fd[0] == fd
                ):
                    ctrl_injected = True
                    ctrl_rec_fd[0] = None
                    raise OSError(fault_errno, f"simulated {fault_errno} on other holder read")
                return real_read(fd, n)

            monkeypatch.setattr("os.rename", vanish_stage_and_fail)
            monkeypatch.setattr("os.open", ctrl_open)
            monkeypatch.setattr("os.read", ctrl_read)
            with pytest.raises(OSError) as ctrl_exc:
                acquire_mkdir_lock(lock_path, timeout=timeout)
            monkeypatch.setattr("os.read", real_read)
            monkeypatch.setattr("os.open", real_open)
            monkeypatch.setattr("os.rename", real_rename)

            assert ctrl_exc.value.errno == fault_errno
            assert ctrl_dropped is True
            assert ctrl_injected is True
            assert lock_path.is_dir()
            rec = json.loads(_owner_file(lock_path, other.token).read_text(encoding="utf-8"))
            assert rec["token"] == other.token
        finally:
            assert other.release() is True

    # Part 2 (unified `_read_regular_file` fault hook, exercised on all platforms):
    win_lock = tmp_path / "g1_unified.lock"
    real_rename = os.rename
    real_file_read = ml._read_regular_file
    win_dropped = False
    win_injected = False

    def win_drop_reply(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        nonlocal win_dropped
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        if Path(dst) == win_lock and not win_dropped:
            win_dropped = True
            raise FileNotFoundError("simulated lost rename reply (unified)")

    def win_hook_read(
        path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
    ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
        nonlocal win_injected
        if (
            win_dropped
            and not win_injected
            and path.parent == win_lock
            and path.name.startswith(LOCK_OWNER_FILE_PREFIX)
        ):
            win_injected = True
            raise OSError(fault_errno, f"simulated {fault_errno} on unified {fault_point}")
        return real_file_read(path, max_bytes)

    monkeypatch.setattr("os.rename", win_drop_reply)
    monkeypatch.setattr(ml, "_read_regular_file", win_hook_read)
    with pytest.raises(OSError) as win_exc:
        acquire_mkdir_lock(win_lock, timeout=timeout)
    monkeypatch.setattr(ml, "_read_regular_file", real_file_read)
    monkeypatch.setattr("os.rename", real_rename)

    assert win_exc.value.errno == fault_errno
    assert win_dropped is True
    assert win_injected is True
    assert not win_lock.exists()

    win_retry = acquire_mkdir_lock(win_lock, timeout=0.0)
    assert win_retry.release() is True


def test_mkdir_lock_context_propagates_release_oserror_and_preserves_body_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """mkdir_lock() propagates release OSError on normal exit, preserves body exceptions."""
    lock_path = tmp_path / "g2.lock"
    real_rename = os.rename

    # 1. Normal exit + single-shot EIO on retirement rename -> OSError propagates (no silent stranded lock).
    eio_once = [False]

    def fail_retire_eio(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if (
            Path(src).parent == lock_path
            and Path(dst).name.startswith("retire-")
            and not eio_once[0]
        ):
            eio_once[0] = True
            raise OSError(errno.EIO, "Input/output error")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", fail_retire_eio)
    with pytest.raises(OSError) as normal_exc, mkdir_lock(lock_path, timeout=0.5):
        assert lock_path.is_dir()
    monkeypatch.setattr("os.rename", real_rename)

    assert normal_exc.value.errno == errno.EIO
    assert eio_once[0] is True
    assert lock_path.is_dir()
    assert _operator_release(lock_path) is True
    assert not lock_path.exists()

    # 2. Normal exit + read-only locktmp directory (POSIX non-root).
    ro_lock = tmp_path / "g2_ro.lock"
    ro_locktmp = _locktmp(ro_lock)
    geteuid = getattr(os, "geteuid", None)
    if os.name == "posix" and (geteuid is None or geteuid() != 0):
        # 2a. An empty one is removed and recreated within the bounded denial retry.
        with mkdir_lock(ro_lock, timeout=0.5):
            ro_locktmp.mkdir(exist_ok=True)
            ro_locktmp.chmod(0o555)
        assert not ro_lock.exists()
        assert not ro_locktmp.exists()
        # 2b. A non-empty read-only locktmp triggers the Q6 direct-unlink fallback so the
        #     holder's lock is still released cleanly rather than stranded.
        pinned = ro_locktmp / "pinned"
        try:
            with mkdir_lock(ro_lock, timeout=0.5):
                ro_locktmp.mkdir(exist_ok=True)
                pinned.write_text("pinned", encoding="utf-8")
                ro_locktmp.chmod(0o555)
            assert not ro_lock.exists()
        finally:
            if ro_locktmp.exists():
                ro_locktmp.chmod(0o755)
                pinned.unlink(missing_ok=True)
                try:
                    ro_locktmp.rmdir()
                except OSError:
                    pass
        assert not ro_lock.exists()

    # 3. Body raises RuntimeError("boom") + retirement rename fails with EIO -> body exception
    #    preserved, warning logged, AND recovery note attached via __notes__ (Review Q6).
    eio_once[0] = False
    captured_token = [""]
    monkeypatch.setattr("os.rename", fail_retire_eio)
    with (
        caplog.at_level(logging.WARNING, logger="strif.mkdir_locking"),
        pytest.raises(RuntimeError, match="boom") as body_exc_info,
        mkdir_lock(lock_path, timeout=0.5) as held_lease,
    ):
        captured_token[0] = held_lease.token
        raise RuntimeError("boom")
    monkeypatch.setattr("os.rename", real_rename)

    assert eio_once[0] is True
    assert any(
        "Failed to release directory lock" in rec.getMessage()
        and str(lock_path) in rec.getMessage()
        for rec in caplog.records
    )
    notes = getattr(body_exc_info.value, "__notes__", [])
    assert any(
        str(lock_path) in note and captured_token[0] in note and "release_mkdir_lock(" in note
        for note in notes
    ), notes
    assert lock_path.is_dir()
    assert _operator_release(lock_path) is True
    assert not lock_path.exists()

    # 4. Split acquire_mkdir_lock() / lock.release() allows exact-owner retry after transient release OSError.
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    eio_once[0] = False
    monkeypatch.setattr("os.rename", fail_retire_eio)
    with pytest.raises(OSError) as split_exc:
        lease.release()
    monkeypatch.setattr("os.rename", real_rename)
    assert split_exc.value.errno == errno.EIO
    assert lock_path.is_dir()
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "huge_format",
    [
        "mkdir_lock/v1." + ("0" * 5000),
        "mkdir_lock/v" + ("9" * 5000) + ".0",
    ],
)
def test_huge_digit_format_version_fails_closed_in_owner_and_retire(
    tmp_path: Path, huge_format: str
) -> None:
    """5000-digit format components stay on fail-closed paths and never raise ValueError."""
    assert ml._parse_format_version(huge_format) is None

    # 1. Huge format string in owner-<token>.json -> kind="unexpected" and LockTimeoutError (no ValueError).
    lock_a = tmp_path / "huge_info.lock"
    tok_a = ml._new_lock_token()
    _write_owner_record(
        lock_a,
        {
            "format": huge_format,
            "lock_name": "huge_info.lock",
            "token": tok_a,
            "owner": _dead_owner_identity(),
        },
    )
    insp = ml._inspect_lock_path(lock_a)
    assert insp.kind == "unexpected"
    assert len(insp.detail) < 200
    with pytest.raises(LockTimeoutError, match="unsupported lock format"):
        acquire_mkdir_lock(lock_a, timeout=0.0, reclaim_dead=True)
    assert _owner_file(lock_a, tok_a).is_file()

    # 2. Huge format string in retire-*.json -> preserved by pruner, next acquire/release works cleanly.
    lock_b = tmp_path / "huge_retire.lock"
    locktmp_b = _locktmp(lock_b)
    locktmp_b.mkdir()
    bad_retire = locktmp_b / f"retire-{ml._new_lock_token()}.json"
    bad_retire.write_text(
        json.dumps(
            {
                "format": huge_format,
                "lock_name": "huge_retire.lock",
                "token": ml._new_lock_token(),
                "owner": _dead_owner_identity(),
            }
        ),
        encoding="utf-8",
    )
    old = time.time() - 10_000
    os.utime(bad_retire, (old, old))
    assert ml._prune_expired_sidecars(lock_b, 60.0) is False
    assert bad_retire.is_file()

    with (
        pytest.raises(RuntimeError, match="body boom"),
        mkdir_lock(lock_b, timeout=0.5),
    ):
        raise RuntimeError("body boom")

    # Subsequent acquire/release succeeds cleanly while preserving the unrecognized receipt intact.
    next_lease = acquire_mkdir_lock(lock_b, timeout=0.5)
    assert next_lease.release() is True
    assert bad_retire.is_file()


def test_malformed_retire_nul_and_unrepresentable_lock_name_do_not_crash(
    tmp_path: Path,
) -> None:
    """Embedded NUL and surrogate lock_names inside retired records never raise ValueError on prune."""
    lock_path = tmp_path / "g4.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()

    nul_name = "bad\x00name"
    surrogate_name = "bad\ud800name"
    assert ml._is_valid_lock_name(nul_name) is False
    assert ml._is_valid_lock_name(surrogate_name) is False

    nul_retire = locktmp / f"retire-{ml._new_lock_token()}.json"
    nul_retire.write_text(
        json.dumps(_dead_owner_record(ml._new_lock_token(), lock_name=nul_name)),
        encoding="utf-8",
    )
    surrogate_retire = locktmp / f"retire-{ml._new_lock_token()}.json"
    surrogate_retire.write_text(
        json.dumps(_dead_owner_record(ml._new_lock_token(), lock_name=surrogate_name)),
        encoding="utf-8",
    )
    old = time.time() - 10_000
    os.utime(nul_retire, (old, old))
    os.utime(surrogate_retire, (old, old))

    # Since lock_name is informational on read (Review Q11), valid expired receipts prune cleanly without crashing.
    assert ml._prune_expired_sidecars(lock_path, 300.0, now_s=time.time() + 1000.0) is True
    assert not nul_retire.exists()
    assert not surrogate_retire.exists()
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    assert lease.release() is True


def test_nested_owner_schema_structure_and_malformed_owner_fail_closed(tmp_path: Path) -> None:
    """Spec v1.0 schema: owner-<token>.json has 8 nested owner keys; flat/malformed records fail closed."""
    lock_path = tmp_path / "schema.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:
        info = json.loads(_owner_file(lock_path, lease.token).read_text(encoding="utf-8"))
        assert set(info.keys()) == {"format", "lock_name", "token", "owner"}
        assert info["format"] == LOCK_FORMAT_VERSION
        assert info["lock_name"] == "schema.lock"
        assert info["token"] == lease.token
        owner_raw: object = info["owner"]
        assert isinstance(owner_raw, dict)
        owner = cast("dict[str, object]", owner_raw)
        owner_keys = set(owner.keys())
        assert owner_keys == {
            "pid",
            "host",
            "machine_id",
            "boot_id",
            "pidns",
            "timens",
            "create_time",
            "start_ticks",
        }
        assert owner["pid"] == os.getpid()
        assert owner["host"] == platform.node()
    finally:
        assert lease.release() is True

    # Flat old-style records and invalid owner sub-objects fail closed everywhere.
    bad_records: list[dict[str, object]] = [
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "bad_0.lock",
            "token": ml._new_lock_token(),
            "pid": 2147483647,
            "host": platform.node(),
        },
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "bad_1.lock",
            "token": ml._new_lock_token(),
            "owner": "not-a-dict",
        },
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "bad_2.lock",
            "token": ml._new_lock_token(),
            "owner": {"pid": True, "host": platform.node()},
        },
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "bad_3.lock",
            "token": ml._new_lock_token(),
            "owner": {"pid": 2147483647, "host": 123},
        },
    ]
    for idx, payload in enumerate(bad_records):
        bad_lock = tmp_path / f"bad_{idx}.lock"
        _write_owner_record(bad_lock, payload)
        assert ml._inspect_lock_path(bad_lock).kind == "unexpected"
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(bad_lock, timeout=0.0, reclaim_dead=True)

        bad_locktmp = _locktmp(bad_lock)
        bad_locktmp.mkdir(exist_ok=True)
        bad_retire = bad_locktmp / f"retire-{ml._new_lock_token()}.json"
        bad_retire.write_text(json.dumps(payload), encoding="utf-8")
        old = time.time() - 10_000
        os.utime(bad_retire, (old, old))
        assert ml._prune_expired_sidecars(bad_lock, 60.0) is False
        assert bad_retire.is_file()


#
# ---- Fork contract, lost locks, and release semantics ----

_FORK_CONTEND_SCRIPT = (
    "import sys\n"
    "from strif import LockTimeoutError, acquire_mkdir_lock\n"
    "try:\n"
    "    acquire_mkdir_lock(sys.argv[1], timeout=0).release()\n"
    "    print('acquired')\n"
    "except LockTimeoutError:\n"
    "    print('timeout')\n"
)

_FORK_UNWIND_SCRIPT = (
    "import os, subprocess, sys\n"
    "from pathlib import Path\n"
    "from strif import mkdir_lock\n"
    "lock, mode, contend = Path(sys.argv[1]), sys.argv[2], sys.argv[3]\n"
    "def contender() -> str:\n"
    "    return subprocess.run([sys.executable, '-c', contend, str(lock)],\n"
    "                          capture_output=True, text=True, check=True).stdout.strip()\n"
    "def body() -> str:\n"
    "    with mkdir_lock(lock) as lease:\n"
    "        sys.stdout.flush()\n"
    "        pid = os.fork()\n"
    "        if pid == 0:\n"
    "            if mode == 'return':\n"
    "                return 'child'\n"
    "            if mode == 'raise':\n"
    "                raise RuntimeError('child unwinds')\n"
    "            if mode == 'exit':\n"
    "                sys.exit(0)\n"
    "            try:\n"
    "                lease.release()\n"
    "            except RuntimeError as exc:\n"
    "                os._exit(0 if 'forked child' in str(exc) else 5)\n"
    "            os._exit(6)\n"
    "        _, status = os.waitpid(pid, 0)\n"
    "        print('child_exit', os.waitstatus_to_exitcode(status), flush=True)\n"
    "        print('during', contender(), flush=True)\n"
    "    print('after', contender(), flush=True)\n"
    "    return 'parent'\n"
    "try:\n"
    "    who = body()\n"
    "except RuntimeError:\n"
    "    who = 'child'\n"
    "if who == 'child':\n"
    "    os._exit(0)\n"
)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires os.fork")
@pytest.mark.parametrize("mode", ["return", "raise", "exit", "release"])
def test_forked_child_never_releases_parents_lock(tmp_path: Path, mode: str) -> None:
    """A forked child that unwinds `with mkdir_lock()` or calls `release()` keeps the parent's lock."""
    lock_path = tmp_path / "fork.lock"
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            _FORK_UNWIND_SCRIPT,
            str(lock_path),
            mode,
            _FORK_CONTEND_SCRIPT,
        ],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=60.0,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    lines = proc.stdout.split("\n")
    assert "child_exit 0" in lines, proc.stdout
    assert "during timeout" in lines, proc.stdout
    assert "after acquired" in lines, proc.stdout
    assert list(tmp_path.iterdir()) == []


_FORK_DURING_RELEASE_SCRIPT = (
    "import faulthandler, os, sys, threading\n"
    "from pathlib import Path\n"
    "import strif.mkdir_locking as ml\n"
    "lock = Path(sys.argv[1])\n"
    "in_release, resume = threading.Event(), threading.Event()\n"
    "real_unlink = ml._unlink_retire_receipt\n"
    "def slow_unlink(locktmp, retire_name):\n"
    "    if threading.current_thread().name == 'releaser':\n"
    "        in_release.set()\n"
    "        resume.wait(30)\n"
    "    return real_unlink(locktmp, retire_name)\n"
    "ml._unlink_retire_receipt = slow_unlink\n"
    "held = ml.acquire_mkdir_lock(lock, timeout=5)\n"
    "releaser = threading.Thread(target=held.release, name='releaser')\n"
    "releaser.start()\n"
    "assert in_release.wait(10)\n"
    "sys.stdout.flush()\n"
    "pid = os.fork()\n"
    "if pid == 0:\n"
    "    faulthandler.dump_traceback_later(20, exit=True)\n"
    "    child = ml.acquire_mkdir_lock(lock, timeout=10)\n"
    "    os._exit(0 if child.release() else 4)\n"
    "_, status = os.waitpid(pid, 0)\n"
    "resume.set()\n"
    "releaser.join(10)\n"
    "print('child_exit', os.waitstatus_to_exitcode(status), flush=True)\n"
)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires os.fork")
def test_child_forked_during_another_threads_release_can_release(tmp_path: Path) -> None:
    """In-process release locks are reset in a forked child, so the child's own release never hangs."""
    lock_path = tmp_path / "fork_release.lock"
    proc = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", _FORK_DURING_RELEASE_SCRIPT, str(lock_path)],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=60.0,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "child_exit 0" in proc.stdout.split("\n"), f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert not lock_path.exists()


def test_split_release_refuses_other_process_and_requires_token(tmp_path: Path) -> None:
    """`MkdirLock.release()` runs only in the acquiring process; `release_mkdir_lock()` needs a token."""
    lock_path = tmp_path / "split.lock"
    lease = acquire_mkdir_lock(lock_path)
    try:
        foreign = MkdirLock(lease.lock_path, lease.token, _owner_pid=os.getpid() + 1)
        with pytest.raises(RuntimeError, match="forked child never owns"):
            foreign.release()
        assert lock_path.is_dir()

        untyped_release = cast(Any, release_mkdir_lock)
        with pytest.raises(TypeError):
            untyped_release(lock_path)
        for bad_token in ("", "abc_DEF-123", "../x", 123):
            with pytest.raises(ValueError, match="invalid lock token"):
                untyped_release(lock_path, token=bad_token)
        # A failed acquire followed by a release can no longer break the holder's lock:
        # the caller has no token for it, and any other token releases nothing.
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert release_mkdir_lock(lock_path, token=ml._new_lock_token()) is False
        assert lock_path.is_dir()
    finally:
        assert lease.release() is True


def test_lost_lock_raises_on_normal_exit_and_warns_after_body_exception(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A lock released or reclaimed under a live `with` block is reported, never silently dropped."""
    lock_path = tmp_path / "lost.lock"
    leases: list[MkdirLock] = []
    successors: list[MkdirLock] = []
    with pytest.raises(LockLostError) as exc_info:
        with mkdir_lock(lock_path) as lease:
            leases.append(lease)
            assert _operator_release(lock_path) is True
            successors.append(acquire_mkdir_lock(lock_path, timeout=0.0))
    assert exc_info.value.lock_path == lock_path
    assert exc_info.value.token == leases[0].token
    assert "may not have been exclusive" in str(exc_info.value)
    rec = json.loads(_owner_file(lock_path, successors[0].token).read_text(encoding="utf-8"))
    assert rec["token"] == successors[0].token
    assert successors[0].release() is True

    with (
        caplog.at_level(logging.WARNING, logger="strif.mkdir_locking"),
        pytest.raises(ValueError, match="body failed"),
    ):
        with mkdir_lock(lock_path):
            assert _operator_release(lock_path) is True
            raise ValueError("body failed")
    assert any("no longer held" in rec.getMessage() for rec in caplog.records)
    assert not lock_path.exists()


def test_release_reports_vanished_admin_dir_while_lock_still_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Guard #1: a transient `.<name>.locktmp/` vanish mid-retire auto-recovers; persistent
    vanishing exhausting retries raises OSError and keeps the lock held (never returns False).
    """
    lock_path = tmp_path / "vanish.lock"
    real_rename = os.rename

    # 1. Transient vanish once -> recreates `.locktmp/` and succeeds.
    lease1 = acquire_mkdir_lock(lock_path)
    removed_once = [0]

    def remove_admin_dir_once(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if removed_once[0] == 0 and Path(dst).name.startswith("retire-"):
            removed_once[0] += 1
            lt = _locktmp(lock_path)
            if lt.is_dir():
                for entry in lt.iterdir():
                    entry.unlink()
                lt.rmdir()
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", remove_admin_dir_once)
    assert lease1.release() is True
    monkeypatch.setattr("os.rename", real_rename)
    assert removed_once == [1]
    assert list(tmp_path.iterdir()) == []

    # 2. Persistent vanish on every retry -> raises OSError while lock remains held.
    lease2 = acquire_mkdir_lock(lock_path)
    removed_all = [0]

    def remove_admin_dir_always(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst).name.startswith("retire-"):
            removed_all[0] += 1
            lt = _locktmp(lock_path)
            if lt.is_dir():
                for entry in lt.iterdir():
                    entry.unlink()
                lt.rmdir()
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", remove_admin_dir_always)
    with pytest.raises(OSError, match="vanished during release"):
        lease2.release()
    monkeypatch.setattr("os.rename", real_rename)
    assert removed_all[0] == ml._LOCKTMP_RACE_RETRIES
    rec = json.loads(_owner_file(lock_path, lease2.token).read_text(encoding="utf-8"))
    assert rec["token"] == lease2.token
    assert lease2.release() is True
    assert list(tmp_path.iterdir()) == []


#
# ---- Strict record validation ----


def _own_identity() -> dict[str, object]:
    return ml._build_owner_identity()


def test_malformed_or_impossible_start_time_never_evicts_live_owner(tmp_path: Path) -> None:
    """Only a recorded start strictly before the live process's start proves PID reuse."""
    own = _own_identity()
    actual_ct = own["create_time"]
    actual_ticks = own["start_ticks"]
    if not isinstance(actual_ct, float):
        pytest.skip("process creation time is unavailable on this platform")

    def live_record(lock_name: str, **owner_overrides: object) -> dict[str, object]:
        return _dead_owner_record(lock_name=lock_name, owner_overrides={**own, **owner_overrides})

    # Malformed values are outside the schema: the record is unexpected and never reclaimed.
    for bad_ct in ("0", -5.0, 0, float("nan"), True):
        lock_path = tmp_path / "malformed.lock"
        payload = live_record(lock_path.name, create_time=bad_ct, start_ticks=None)
        _write_owner_record(lock_path, payload)
        owner_file = _only_owner_file(lock_path)
        raw = owner_file.read_bytes()
        assert ml._inspect_lock_path(lock_path).kind == "unexpected"
        with pytest.raises(LockTimeoutError, match="invalid owner"):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert owner_file.read_bytes() == raw
        owner_file.unlink()
        lock_path.rmdir()

    # A start after the live process's start is impossible: unknown, never proof of reuse.
    lock_path = tmp_path / "impossible.lock"
    _write_owner_record(
        lock_path, live_record(lock_path.name, create_time=actual_ct + 1000.0, start_ticks=None)
    )
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lock_path.is_dir()
    assert _operator_release(lock_path) is True
    if isinstance(actual_ticks, int):
        _write_owner_record(lock_path, live_record(lock_path.name, start_ticks=actual_ticks + 1000))
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert _operator_release(lock_path) is True

    # Control: a valid earlier start on the same live PID is a recycled PID and is reclaimed.
    recycled = live_record(lock_path.name, create_time=actual_ct - 30.0, start_ticks=None)
    if isinstance(actual_ticks, int) and actual_ticks > 0:
        recycled = live_record(
            lock_path.name, create_time=actual_ct - 30.0, start_ticks=actual_ticks - 1
        )
    _write_owner_record(lock_path, recycled)
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True


@pytest.mark.parametrize(
    "lock_name",
    [
        None,
        "",
        "a\x00b.lock",
        "a/b.lock",
        "a\\b.lock",
        ".",
        "..",
        ".x.lock.locktmp",
        "tab\t.lock",
        "trailing.",
        "trailing ",
        "CON",
        "nul.lock",
    ],
)
def test_record_lock_name_is_informational_and_never_rejects_on_read(
    tmp_path: Path, lock_name: str | None
) -> None:
    """
    Review Q11: `lock_name` is informational/optional on read — missing or arbitrary values
    in `owner-<token>.json` never reject a valid record as `"invalid"`, while `acquire_mkdir_lock`
    still validates the caller's `lock_path` basename.
    """
    lock_path = tmp_path / "named.lock"
    payload = _dead_owner_record(lock_name=lock_path.name)
    if lock_name is None:
        del payload["lock_name"]
    else:
        payload["lock_name"] = lock_name
    _write_owner_record(lock_path, payload)
    assert ml._inspect_lock_path(lock_path).kind == "valid"
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


def test_non_generated_token_is_unexpected_and_fails_closed(
    tmp_path: Path,
) -> None:
    """The generated token grammar is normative for both filenames and JSON bodies."""
    # Non-generated token in filename fails the owner-<TOKEN>.json entry regex.
    lock_a = tmp_path / "grammar_name.lock"
    _write_owner_record(
        lock_a,
        _dead_owner_record("abc_DEF-123", lock_name=lock_a.name),
        filename="owner-abc_DEF-123.json",
    )
    with pytest.raises(LockTimeoutError, match="unexpected entry"):
        acquire_mkdir_lock(lock_a, timeout=0.0)
    assert lock_a.is_dir()
    assert not _locktmp(lock_a).exists()

    # Valid filename with non-generated token inside JSON body fails with "invalid token".
    lock_b = tmp_path / "grammar_body.lock"
    _write_owner_record(lock_b, _dead_owner_record("abc_DEF-123", lock_name=lock_b.name))
    with pytest.raises(LockTimeoutError, match="invalid token"):
        acquire_mkdir_lock(lock_b, timeout=0.0)
    assert lock_b.is_dir()
    assert not _locktmp(lock_b).exists()


def test_timeout_message_neutralizes_hostile_owner_host(tmp_path: Path) -> None:
    """Control characters, lone surrogates, or a huge host never reach the timeout message."""
    for host in ("db01\n\x1b[2J\x1b[H", "h\ud800", "x" * 60_000, "\u202eevil"):
        lock_path = tmp_path / "host.lock"
        _write_owner_record(
            lock_path, _dead_owner_record(lock_name=lock_path.name, owner_overrides={"host": host})
        )
        with pytest.raises(LockTimeoutError) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        msg = str(exc_info.value)
        msg.encode("utf-8")
        assert msg.isprintable()
        assert len(msg) < 1_000
        assert exc_info.value.holder_token is None
        _only_owner_file(lock_path).unlink()
        lock_path.rmdir()
    # A valid host name of the maximum length is shown whole, so operators can find it.
    long_host = "h" * 200 + ".example.internal"
    lock_path = tmp_path / "long_host.lock"
    _write_owner_record(
        lock_path,
        _dead_owner_record(lock_name=lock_path.name, owner_overrides={"host": long_host}),
    )
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0, reclaim_dead=False)
    assert f"host={long_host!r}" in str(exc_info.value)
    assert _operator_release(lock_path) is True
    for fmt in ("mkdir_lock/v1.0\n\x1b[2J", "x\ud800" * 100, "\u202e" + "y" * 10_000):
        lock_path = tmp_path / "format.lock"
        payload = _dead_owner_record(lock_name=lock_path.name)
        payload["format"] = fmt
        _write_owner_record(lock_path, payload)
        with pytest.raises(LockTimeoutError, match="unsupported lock format") as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        msg = str(exc_info.value)
        msg.encode("utf-8")
        assert msg.isprintable() and len(msg) < 1_000
        _only_owner_file(lock_path).unlink()
        lock_path.rmdir()


def test_reserved_and_unsafe_lock_names_are_rejected_at_acquisition(tmp_path: Path) -> None:
    """A lock may not be named like an admin directory or Windows alias, and every writable name is readable."""
    # On a case-insensitive volume `.x.LOCKTMP` is lock `x`'s `.x.locktmp/`, so the
    # reserved suffix is matched in any letter case. Trailing dots/spaces and DOS device
    # names alias across platforms and are rejected everywhere (Astra P3).
    names = [
        ".a.lock.locktmp",
        ".locktmp",
        ".x.LOCKTMP",
        ".a.lock.LockTmp",
        ".x.loc\u212atmp",
        "tab\t.lock",
        "bad\udcff.lock",
        "x" * 256,
        "trailing.",
        "trailing ",
        "CON",
        "con.lock",
        "CON .lock",
        "PRN",
        "AUX",
        "NUL",
        "nul.lock",
        "nul  .lock",
        "COM1",
        "com9.lock",
        "LPT1",
        "lpt9.lock",
    ]
    if sys.platform != "win32":  # On Windows a backslash separates path components.
        names.append("back\\slash.lock")
    for name in names:
        with pytest.raises(ValueError, match="invalid lock path name") as exc_info:
            acquire_mkdir_lock(tmp_path / name, timeout=0.0)
        assert "at most 255 characters" in str(exc_info.value)
        assert "printable" not in str(exc_info.value)
        with pytest.raises(ValueError, match="invalid lock path name"):
            release_mkdir_lock(tmp_path / name, token=ml._new_lock_token())
        assert not ml._is_valid_lock_name(name)
    assert list(tmp_path.iterdir()) == []
    # The fixed fold table matches what full Unicode case folding does to the suffix.
    folding_into_suffix = {
        chr(cp)
        for cp in range(0x110000)
        if chr(cp).casefold() in set(ml._LOCKTMP_SUFFIX) and chr(cp).casefold() != chr(cp)
    }
    assert folding_into_suffix == {*"LOCKTMP", "\u212a"}
    for ch in folding_into_suffix:
        assert ch.translate(ml._LOCKTMP_CASE_FOLD) == ch.casefold()
    # Ordinary dotted names and non-reserved names like CON1/COM0/LPT0 remain valid.
    for valid_name in (".hidden.lock", "CON1.lock", "COM0.lock", "LPT0.lock"):
        with mkdir_lock(tmp_path / valid_name):
            pass
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission semantics")
def test_posix_permission_errors_name_the_cross_user_precondition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EACCES/EPERM report the same-user precondition; a denied rename onto a held lock waits."""
    lock_path = tmp_path / "perm.lock"
    real_mkdir = os.mkdir
    real_rename = os.rename

    def deny_stage_mkdir(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path).name.startswith("stage-"):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr("os.mkdir", deny_stage_mkdir)
    with pytest.raises(PermissionError, match="same user") as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert exc_info.value.errno == errno.EACCES
    monkeypatch.setattr("os.mkdir", real_mkdir)

    def deny_commit(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_path:
            raise PermissionError(errno.EPERM, "Operation not permitted", str(src))
        real_rename(src, dst, *args, **kwargs)

    # Denied while this user's lock is held (SMB reporting contention as EACCES): treated
    # as contention, with the denial named in the timeout message.
    holder = acquire_mkdir_lock(lock_path)
    monkeypatch.setattr("os.rename", deny_commit)
    try:
        with pytest.raises(LockTimeoutError, match="treated as contention") as timeout_info:
            acquire_mkdir_lock(lock_path, timeout=0.05, poll_interval=0.01)
        assert timeout_info.value.holder_token == holder.token
    finally:
        monkeypatch.setattr("os.rename", real_rename)
        assert holder.release() is True

    # Denied while the lock path is absent: a real permission problem, raised promptly.
    monkeypatch.setattr("os.rename", deny_commit)
    with pytest.raises(PermissionError, match="cannot publish lock"):
        acquire_mkdir_lock(lock_path, timeout=5.0)
    monkeypatch.setattr("os.rename", real_rename)
    assert list(tmp_path.iterdir()) == []


def test_contention_polling_is_jittered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Waiters sleep between 0.5x and 1.5x of `poll_interval` so they do not poll in phase."""
    lock_path = tmp_path / "jitter.lock"
    sleeps: list[float] = []

    class _StopPolling(Exception):
        pass

    def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 12:
            raise _StopPolling

    holder = acquire_mkdir_lock(lock_path)
    try:
        monkeypatch.setattr(ml.time, "sleep", record_sleep)
        with pytest.raises(_StopPolling):
            acquire_mkdir_lock(lock_path, timeout=60.0, poll_interval=0.1)
    finally:
        monkeypatch.undo()
        assert holder.release() is True
    assert len(sleeps) == 12
    assert all(0.05 - 1e-9 <= s <= 0.15 + 1e-9 for s in sleeps), sleeps
    assert len({round(s, 6) for s in sleeps}) > 1
    assert list(tmp_path.iterdir()) == []


#
# ---- Ambiguous commit recovery matrix ----

_RenameMode = (
    str  # ok, lost_reply, pruned, eio_after, eio_before, interrupt_after, interrupt_before
)
_RecordFault = str  # none, enoent_once, eio_once, estale_once, enoent_always

# (rename mode, record fault after the commit, lock held by another process, expected outcome).
# Outcomes: "acquired"; "timeout" (the other holder is intact); "<Error>:absent" (raised,
# nothing left behind); "<Error>:ours" (raised, our record stays at lock_path: fail closed).
_COMMIT_RECOVERY_CASES: list[tuple[_RenameMode, _RecordFault, bool, str]] = [
    ("ok", "none", False, "acquired"),
    ("ok", "enoent_once", False, "acquired"),
    ("lost_reply", "none", False, "acquired"),
    ("lost_reply", "enoent_once", False, "acquired"),
    ("lost_reply", "eio_once", False, "OSError:absent"),
    ("lost_reply", "estale_once", False, "OSError:absent"),
    ("lost_reply", "enoent_always", False, "OSError:ours"),
    ("pruned", "none", False, "acquired"),
    ("pruned", "enoent_once", False, "acquired"),
    ("eio_after", "none", False, "OSError:absent"),
    ("eio_after", "enoent_once", False, "OSError:absent"),
    ("eio_after", "enoent_always", False, "OSError:ours"),
    ("eio_before", "none", False, "OSError:absent"),
    ("interrupt_after", "none", False, "KeyboardInterrupt:absent"),
    ("interrupt_after", "enoent_once", False, "KeyboardInterrupt:absent"),
    ("interrupt_before", "none", False, "KeyboardInterrupt:absent"),
    ("ok", "none", True, "timeout"),
    ("pruned", "none", True, "timeout"),
    ("pruned", "enoent_once", True, "timeout"),
]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX pinned-handle record reads")
@pytest.mark.parametrize(
    ("rename_mode", "record_fault", "contended", "expected"), _COMMIT_RECOVERY_CASES
)
def test_ambiguous_commit_recovery_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rename_mode: _RenameMode,
    record_fault: _RecordFault,
    contended: bool,
    expected: str,
) -> None:
    """Every ambiguous commit ends in a lease, a clean failure, or a fail-closed record we own."""
    lock_path = tmp_path / "commit.lock"
    holder = acquire_mkdir_lock(lock_path) if contended else None
    real_rename = os.rename
    real_open = os.open
    renamed: list[bool] = []
    faults_fired: list[str] = []
    armed = [False]

    def faulty_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) != lock_path or renamed:
            return real_rename(src, dst, *args, **kwargs)
        renamed.append(True)
        if rename_mode == "pruned":
            ml._remove_flat_dir(Path(src))
            return real_rename(src, dst, *args, **kwargs)
        if rename_mode.endswith("_before"):
            raise (
                KeyboardInterrupt
                if rename_mode.startswith("interrupt")
                else OSError(errno.EIO, "simulated I/O error before commit")
            )
        real_rename(src, dst, *args, **kwargs)
        armed[0] = True
        if rename_mode == "lost_reply":
            raise FileNotFoundError(errno.ENOENT, "simulated lost RENAME reply")
        if rename_mode == "eio_after":
            raise OSError(errno.EIO, "simulated I/O error after commit")
        if rename_mode == "interrupt_after":
            raise KeyboardInterrupt

    def faulty_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        p = Path(path)
        if (
            armed[0]
            and p.parent == lock_path
            and p.name.startswith(LOCK_OWNER_FILE_PREFIX)
            and record_fault != "none"
            and (record_fault == "enoent_always" or not faults_fired)
        ):
            faults_fired.append(record_fault)
            code = {"eio_once": errno.EIO, "estale_once": errno.ESTALE}.get(
                record_fault, errno.ENOENT
            )
            raise OSError(code, os.strerror(code), str(p))
        return real_open(path, flags, mode, dir_fd=dir_fd)

    if rename_mode == "pruned":
        armed[0] = True
    monkeypatch.setattr("os.rename", faulty_rename)
    monkeypatch.setattr("os.open", faulty_open)
    lease: MkdirLock | None = None
    raised: BaseException | None = None
    try:
        lease = acquire_mkdir_lock(lock_path, timeout=0.5, poll_interval=0.01)
    except (OSError, LockTimeoutError, KeyboardInterrupt) as exc:
        raised = exc
    finally:
        monkeypatch.undo()

    assert renamed == [True]
    outcome, _, state = expected.partition(":")
    if record_fault != "none" and outcome != "acquired" and rename_mode != "pruned":
        assert faults_fired, "the record fault never fired"
    if outcome == "acquired":
        assert lease is not None and raised is None
        rec = json.loads(_owner_file(lock_path, lease.token).read_text(encoding="utf-8"))
        assert rec["token"] == lease.token
        assert lease.release() is True
    elif outcome == "timeout":
        assert isinstance(raised, LockTimeoutError) and holder is not None
        assert raised.holder_token == holder.token
        assert holder.release() is True
    else:
        assert lease is None and type(raised).__name__ == outcome, repr(raised)
        if state == "ours":
            rec = json.loads(_only_owner_file(lock_path).read_text(encoding="utf-8"))
            assert rec["owner"]["pid"] == os.getpid()
            assert release_mkdir_lock(lock_path, token=rec["token"]) is True
    assert list(tmp_path.iterdir()) == []


#
# ---- Review I: pickling, namespaces, re-entry, crash leftovers, transient denials ----


def test_lock_errors_survive_pickling() -> None:
    """Both exceptions keep their message and keyword-only attributes across pickling."""
    timeout_exc = LockTimeoutError(
        "busy", lock_path=Path("/x/a.lock"), holder_token="tok", holder_state="running"
    )
    copy = pickle.loads(pickle.dumps(timeout_exc))
    assert type(copy) is LockTimeoutError
    assert (copy.args, copy.lock_path, copy.holder_token, copy.holder_state) == (
        ("busy",),
        Path("/x/a.lock"),
        "tok",
        "running",
    )
    # Without a verdict, the state is the one that never invites a silent retry loop.
    assert LockTimeoutError("busy", lock_path=Path("/x/a.lock")).holder_state == "unknown"
    lost_exc = LockLostError("lost", lock_path=Path("/y/b.lock"), token="tk")
    copy2 = pickle.loads(pickle.dumps(lost_exc))
    assert type(copy2) is LockLostError
    assert (copy2.args, copy2.lock_path, copy2.token) == (("lost",), Path("/y/b.lock"), "tk")


def test_lock_timeout_in_a_process_pool_worker_does_not_break_the_pool(tmp_path: Path) -> None:
    """A `LockTimeoutError` raised in a worker reaches the caller, and the pool stays usable."""
    script = tmp_path / "pool_script.py"
    script.write_text(
        "import concurrent.futures, sys\n"
        "from strif import LockTimeoutError, acquire_mkdir_lock\n"
        "def contend(path):\n"
        "    return acquire_mkdir_lock(path, timeout=0.0)\n"
        "def three():\n"
        "    return 3\n"
        "if __name__ == '__main__':\n"
        "    lease = acquire_mkdir_lock(sys.argv[1])\n"
        "    with concurrent.futures.ProcessPoolExecutor(max_workers=1) as pool:\n"
        "        try:\n"
        "            pool.submit(contend, sys.argv[1]).result(timeout=60)\n"
        "        except LockTimeoutError as exc:\n"
        "            print('timeout', exc.holder_token == lease.token, flush=True)\n"
        "        print('next', pool.submit(three).result(timeout=60), flush=True)\n"
        "    print('released', lease.release(), flush=True)\n",
        encoding="utf-8",
    )
    lock_path = tmp_path / "locks" / "pool.lock"
    lock_path.parent.mkdir()
    proc = subprocess.run(
        [sys.executable, str(script), str(lock_path)],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=120.0,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split("\n")[:3] == ["timeout True", "next 3", "released True"]
    assert list(lock_path.parent.iterdir()) == []


def test_nstgid_decides_whether_procfs_belongs_to_our_pid_namespace() -> None:
    """One `NStgid` entry equal to our PID means procfs is ours; more entries mean a foreign one."""
    assert ml._nstgid_names_only("Name:\tpython\nNStgid:\t42\n", 42) is True
    assert ml._nstgid_names_only("NStgid:\t4242\t42\n", 42) is False
    assert ml._nstgid_names_only("NStgid:\t7\n", 42) is False
    assert ml._nstgid_names_only("Name:\tpython\n", 42) is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux procfs only")
def test_foreign_procfs_makes_local_liveness_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under a /proc of another PID namespace, nothing is read from it and nothing is reclaimed."""
    lock_path = tmp_path / "foreign_proc.lock"
    _write_owner_record(
        lock_path, _dead_owner_record(_tok("foreign-proc"), lock_name=lock_path.name)
    )
    monkeypatch.setattr(ml, "_procfs_is_own_pidns", lambda: False)
    assert ml._local_pidns() is None
    assert ml._platform_pid_info(os.getpid()) is None
    owner = ml._build_owner_identity()
    assert (owner["pidns"], owner["create_time"], owner["start_ticks"]) == (None, None, None)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    monkeypatch.undo()
    assert _operator_release(lock_path) is True


def test_zombie_thread_group_leader_with_live_threads_is_alive() -> None:
    """State `Z` proves death only when `num_threads` (field 20) is at most 1."""

    def stat_line(state: str, num_threads: int) -> str:
        # Fields 4-19, then num_threads (20), itrealvalue (21), starttime (22), and more.
        fields = ["0"] * 16 + [str(num_threads), "0", "500", "0", "0"]
        return f"1234 (leader) {state} " + " ".join(fields)

    assert ml._parse_linux_proc_stat(stat_line("Z", 2), clk_tck=100, boot_time_s=1000) == (
        True,
        1005.0,
        500,
    )
    for threads in (0, 1):
        assert ml._parse_linux_proc_stat(
            stat_line("Z", threads), clk_tck=100, boot_time_s=1000
        ) == (False, None, None)
    assert ml._parse_linux_proc_stat(stat_line("X", 3), clk_tck=100, boot_time_s=1000) == (
        False,
        None,
        None,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_release_reentered_from_a_signal_handler_does_not_deadlock(tmp_path: Path) -> None:
    """A signal handler that releases while its thread is inside `release()` proceeds."""
    script = (
        "import os, signal, sys\n"
        "import strif.mkdir_locking as ml\n"
        "from strif import acquire_mkdir_lock\n"
        "lease = acquire_mkdir_lock(sys.argv[1])\n"
        "results = []\n"
        "signal.signal(signal.SIGUSR1, lambda *_: results.append(('handler', lease.release())))\n"
        "real_touch = ml._touch_owner_file_best_effort\n"
        "fired = []\n"
        "def touch(*args, **kwargs):\n"
        "    if not fired:\n"
        "        fired.append(True)\n"
        "        os.kill(os.getpid(), signal.SIGUSR1)\n"
        "    return real_touch(*args, **kwargs)\n"
        "ml._touch_owner_file_best_effort = touch\n"
        "results.append(('outer', lease.release()))\n"
        "print(results, flush=True)\n"
    )
    lock_path = tmp_path / "locks" / "reentry.lock"
    lock_path.parent.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", script, str(lock_path)],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=60.0,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[('handler', True), ('outer', False)]"
    assert list(lock_path.parent.iterdir()) == []


def test_stage_lost_while_being_built_is_staged_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stage pruned before its record is written, or a retransmitted MKDIR, restages."""
    lock_path = tmp_path / "restage.lock"
    real_open = os.open
    real_mkdir = os.mkdir
    pruned: list[str] = []

    def pruning_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        p = Path(path)
        if (
            p.name.startswith(LOCK_OWNER_FILE_PREFIX)
            and p.parent.name.startswith("stage-")
            and not pruned
        ):
            pruned.append(p.parent.name)
            os.rmdir(p.parent)
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr("os.open", pruning_open)
    lease = acquire_mkdir_lock(lock_path, timeout=5.0)
    assert len(pruned) == 1 and pruned[0] != f"stage-{lease.token}"
    assert lease.release() is True

    # Past the deadline (always the case after a pause longer than the retention period),
    # the caller gets `LockTimeoutError`, not a raw `FileNotFoundError`.
    pruned.clear()
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    monkeypatch.setattr("os.open", real_open)
    assert list(tmp_path.iterdir()) == []

    retransmitted: list[str] = []

    def retransmitting_mkdir(path: Any, *args: Any, **kwargs: Any) -> None:
        real_mkdir(path, *args, **kwargs)
        if Path(path).name.startswith("stage-") and not retransmitted:
            retransmitted.append(Path(path).name)
            raise FileExistsError(errno.EEXIST, "File exists", str(path))

    monkeypatch.setattr("os.mkdir", retransmitting_mkdir)
    lease = acquire_mkdir_lock(lock_path, timeout=5.0)
    monkeypatch.setattr("os.mkdir", real_mkdir)
    assert len(retransmitted) == 1 and retransmitted[0] != f"stage-{lease.token}"
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("error_class", [FileNotFoundError, FileExistsError])
@pytest.mark.parametrize("failing_step", ["flush-file", "flush-dir", "close"])
def test_flush_error_is_never_taken_for_a_vanished_stage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_class: type[OSError],
    failing_step: str,
) -> None:
    """
    Review N4: a failed flush (of the record, of the stage directory, or on `close()`)
    under `fsync=True` fails the acquisition with its own error, whatever its class. On
    Windows CPython builds `FileNotFoundError` or `FileExistsError` from some Win32 codes
    (53, 67, 183), which must not read as a vanished stage and restage until the deadline.
    """
    if failing_step == "flush-dir" and not ml._O_DIRECTORY:
        pytest.skip("directories are not flushed on this platform")
    lock_path = tmp_path / "flush.lock"
    code = errno.ENOENT if error_class is FileNotFoundError else errno.EEXIST
    attempts: list[str] = []
    real_flush = ml._fsync_if_supported
    real_open = os.open
    real_close = os.close
    record_fds: set[int] = set()

    def failing_flush(fd: int) -> None:
        step = "flush-dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "flush-file"
        if step == failing_step:
            attempts.append(step)
            raise error_class(code, "simulated flush failure")
        real_flush(fd)

    def track_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        fd = real_open(path, flags, mode, dir_fd=dir_fd)
        if Path(path).name.startswith(LOCK_OWNER_FILE_PREFIX) and flags & os.O_CREAT:
            record_fds.add(fd)
        return fd

    def failing_close(fd: int) -> None:
        real_close(fd)
        if fd in record_fds:
            record_fds.discard(fd)
            attempts.append("close")
            raise error_class(code, "simulated flush failure on close")

    monkeypatch.setattr(ml, "_fsync_if_supported", failing_flush)
    if failing_step == "close":
        monkeypatch.setattr("os.open", track_open)
        monkeypatch.setattr("os.close", failing_close)
    start = time.monotonic()
    with pytest.raises(error_class, match="simulated flush failure"):
        acquire_mkdir_lock(lock_path, timeout=5.0, poll_interval=0.01, fsync=True)
    elapsed = time.monotonic() - start
    monkeypatch.undo()
    assert attempts == [failing_step]
    assert elapsed < 2.5
    assert list(tmp_path.iterdir()) == []


def test_zero_length_crash_leftovers_are_pruned_after_retention(tmp_path: Path) -> None:
    """
    Zero-length `retire-<id>.json` files, and `stage-<tok>` / `clean-<id>` dirs holding an
    empty `owner-<tok>.json` record (writer crashes or data lost in an unclean shutdown),
    are pruned once aged; non-empty unrecognised files stay.
    """
    lock_path = tmp_path / "crash.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    empty_retire = locktmp / f"retire-{ml._new_lock_token()}.json"
    empty_retire.write_bytes(b"")
    stage_tok = ml._new_lock_token()
    stage_dir = locktmp / f"stage-{stage_tok}"
    stage_dir.mkdir()
    stage_owner = _owner_file(stage_dir, stage_tok)
    stage_owner.write_bytes(b"")
    clean_dir = locktmp / f"clean-{ml._new_lock_token()}"
    clean_dir.mkdir()
    clean_owner = _owner_file(clean_dir, ml._new_lock_token())
    clean_owner.write_bytes(b"")
    junk_retire = locktmp / f"retire-{ml._new_lock_token()}.json"
    junk_retire.write_bytes(b"not a retire record")
    everything = sorted(p.name for p in locktmp.iterdir())

    # Fresh leftovers stay: their writers may still be between create and write.
    assert ml._prune_expired_sidecars(lock_path, 60.0) is False
    assert sorted(p.name for p in locktmp.iterdir()) == everything

    old = time.time() - 10_000
    for entry in (
        empty_retire,
        stage_owner,
        clean_owner,
        junk_retire,
        stage_dir,
        clean_dir,
    ):
        os.utime(entry, (old, old))
    retire_st = os.lstat(empty_retire)
    assert ml._prune_expired_sidecars(lock_path, 60.0) is True
    remaining = sorted(p.name for p in locktmp.iterdir())
    assert stage_dir.name not in remaining
    assert clean_dir.name not in remaining
    assert junk_retire.name in remaining
    if sys.platform == "win32":
        assert remaining == [junk_retire.name]
    else:
        # On POSIX, retire-*.json age uses max(st_mtime, st_ctime) (Guard #3), so
        # os.utime refreshes ctime and empty_retire waits until ctime ages past retention_s.
        assert empty_retire.name in remaining
        assert (
            ml._prune_expired_sidecars(
                lock_path, 60.0, now_s=max(retire_st.st_mtime, retire_st.st_ctime) + 61.0
            )
            is True
        )
        assert sorted(p.name for p in locktmp.iterdir()) == [junk_retire.name]


def test_release_whose_rename_reply_is_lost_reports_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A release rename that committed but reported ENOENT still releases cleanly (Guard #4)."""
    lock_path = tmp_path / "lost_reply.lock"
    real_rename = os.rename
    lost: list[str] = []

    def lost_reply_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        real_rename(src, dst, *args, **kwargs)
        if Path(dst).name.startswith("retire-") and not lost:
            lost.append(Path(dst).name)
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(src))

    with mkdir_lock(lock_path):
        monkeypatch.setattr("os.rename", lost_reply_rename)
    assert len(lost) == 1 and lost[0].startswith("retire-")
    assert list(tmp_path.iterdir()) == []

    lost.clear()
    lease = acquire_mkdir_lock(lock_path)
    assert lease.release() is True
    assert len(lost) == 1 and lost[0].startswith("retire-")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("node", ["", "bell\x07host", "bidi\u202eoverride", "h" * 256])
def test_unusual_node_name_is_recorded_as_unknown_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, node: str
) -> None:
    """An empty or text-invalid OS node name is recorded as `"(none)"` and never matches local scope."""
    monkeypatch.setattr(platform, "node", lambda: node)
    lock_path = tmp_path / "node.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=1.0)
    info = json.loads(_owner_file(lock_path, lease.token).read_text(encoding="utf-8"))
    assert info["owner"]["host"] == "(none)"
    assert ml._probe_owner_liveness(info["owner"]) is None
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


def test_every_record_the_writer_produces_passes_its_reader(tmp_path: Path) -> None:
    """Owner and lock record written here are accepted by the strict readers."""
    owner = ml._build_owner_identity()
    assert ml._validate_owner(owner) is not None
    lock_path = tmp_path / "roundtrip.lock"
    lease = acquire_mkdir_lock(lock_path)
    assert ml._parse_owner_record(_owner_file(lock_path, lease.token).read_bytes()) is not None
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


def test_waiter_sleeps_after_repeated_absent_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cached negative lookup of a held lock (NFSv4) does not turn polling into a spin."""
    lock_path = tmp_path / "negative_lookup.lock"
    holder = acquire_mkdir_lock(lock_path)
    attempts = 0
    real_rename = os.rename

    def counting_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal attempts
        if Path(dst) == lock_path:
            attempts += 1
        real_rename(src, dst, *args, **kwargs)

    def always_absent(_path: Path, **_kwargs: Any) -> _LockInspection:
        return _LockInspection(kind="absent")

    monkeypatch.setattr("os.rename", counting_rename)
    monkeypatch.setattr(ml, "_inspect_lock_path", always_absent)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.3, poll_interval=0.05)
    monkeypatch.undo()
    assert 2 <= attempts <= 40, attempts
    assert holder.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("err", [errno.EACCES, errno.EPERM, errno.EBUSY])
def test_release_retries_transient_denials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err: int
) -> None:
    """EACCES, EPERM, and EBUSY from the release rename or `.locktmp/` creation are retried."""
    lock_path = tmp_path / "transient.lock"
    real_rename = os.rename
    real_mkdir = os.mkdir
    rename_failures = 0
    mkdir_failures = 0

    def flaky_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal rename_failures
        if Path(dst).name.startswith("retire-") and rename_failures < 3:
            rename_failures += 1
            raise OSError(err, os.strerror(err), str(src))
        real_rename(src, dst, *args, **kwargs)

    def flaky_mkdir(path: Any, mode: int = 0o777, *, dir_fd: int | None = None) -> None:
        nonlocal mkdir_failures
        if Path(path) == _locktmp(lock_path) and mkdir_failures < 2:
            mkdir_failures += 1
            raise OSError(err, os.strerror(err), str(path))
        real_mkdir(path, mode, dir_fd=dir_fd)

    lease = acquire_mkdir_lock(lock_path)
    monkeypatch.setattr("os.rename", flaky_rename)
    monkeypatch.setattr("os.mkdir", flaky_mkdir)
    assert lease.release() is True
    monkeypatch.undo()
    assert (rename_failures, mkdir_failures) == (3, 2)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission semantics")
def test_persistent_release_denial_raises_after_bounded_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A denial that outlasts the retry window raises with the hint; the lock stays held."""
    lock_path = tmp_path / "denied.lock"
    real_rename = os.rename

    def deny_release(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst).name.startswith("retire-"):
            raise PermissionError(errno.EACCES, "Permission denied", str(src))
        real_rename(src, dst, *args, **kwargs)

    lease = acquire_mkdir_lock(lock_path)
    monkeypatch.setattr(ml, "_WIN_RETRY_S", 0.05)
    monkeypatch.setattr("os.rename", deny_release)
    with pytest.raises(PermissionError, match="same user"):
        lease.release()
    monkeypatch.undo()
    assert _owner_file(lock_path, lease.token).is_file()
    assert not _locktmp(lock_path).exists()
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission semantics")
def test_reclaim_denial_names_cross_user_only_for_another_users_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A denied reclaim of this user's dead lock is transient; of another user's, it is not."""
    lock_path = tmp_path / "reclaim_denied.lock"
    _write_owner_record(lock_path, _dead_owner_record(_tok("q-denied"), lock_name=lock_path.name))
    insp = ml._inspect_lock_path(lock_path)
    real_rename = os.rename
    denials = 0

    def deny_reclaim(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal denials
        if Path(dst).name.startswith("retire-"):
            denials += 1
            raise PermissionError(errno.EACCES, "Permission denied", str(src))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(ml, "_WIN_RETRY_S", 0.02)
    monkeypatch.setattr("os.rename", deny_reclaim)
    assert ml._reclaim_dead_lock(lock_path, insp, own_uid=insp.uid) == "failed"
    assert ml._reclaim_dead_lock(lock_path, insp, own_uid=insp.uid + 1) == "denied"
    with caplog.at_level(logging.WARNING, logger=ml.log.name):
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.05, poll_interval=0.01)
    assert denials >= 3
    assert "Cannot reclaim" not in caplog.text
    monkeypatch.undo()
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True
    # Unified protocol deletes the receipt immediately — zero leftover `.locktmp/`!
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission semantics")
def test_contender_fails_fast_on_another_users_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused commit onto another user's lock raises at once and leaves no `.locktmp/`."""
    lock_path = tmp_path / "other_user.lock"
    holder = acquire_mkdir_lock(lock_path)
    real_inspect = ml._inspect_lock_path
    real_rename = os.rename

    def other_users_lock(path: Path, **kwargs: Any) -> _LockInspection:
        insp = real_inspect(path, **kwargs)
        if path == lock_path and insp.kind == "valid":
            return dataclasses.replace(insp, uid=insp.uid + 1)
        return insp

    def deny_commit(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_path:
            raise PermissionError(errno.EPERM, "Operation not permitted", str(src))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(ml, "_inspect_lock_path", other_users_lock)
    monkeypatch.setattr("os.rename", deny_commit)
    start = time.monotonic()
    with pytest.raises(PermissionError, match="belongs to uid") as exc_info:
        acquire_mkdir_lock(lock_path, timeout=30.0)
    assert time.monotonic() - start < 5.0
    assert "same user" in str(exc_info.value)
    monkeypatch.undo()
    assert not _locktmp(lock_path).exists()
    assert holder.release() is True
    assert list(tmp_path.iterdir()) == []


_EARLIER_BOOT_ID = "00000000-0000-4000-8000-000000000000"
_EARLIER_BOOT_TOKEN = "20000101T000000Z-000000-earlierboot1"


def _always_local_fs(_path: Path) -> bool:
    return True


def _earlier_boot_tok(suffix: str) -> str:
    """Return a valid lock token with a UTC timestamp strictly before any modern host's boot."""
    cleaned = re.sub(r"[^0-9a-z]", "", suffix.lower())[:24] or "old"
    return f"20000101T000000Z-000000-{cleaned}"


@pytest.mark.skipif(
    (ml._local_boot_id() or "boot:").startswith("boot:"), reason="needs an exact kernel boot id"
)
def test_owner_from_an_earlier_boot_of_this_host_is_reclaimed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same host, verified local FS, earlier token timestamp, and initial PID ns: owner exited."""
    lock_path = tmp_path / "reboot.lock"
    if sys.platform.startswith("linux"):
        # The rule holds only in the initial PID namespace; pin it so the test means the same
        # thing when the suite itself runs in a container.
        def initial_pidns(**_kwargs: bool) -> str:
            return ml._INITIAL_PIDNS

        monkeypatch.setattr(ml, "_local_pidns", initial_pidns)
    # A PID that is alive now: the boot rule decides without probing it, when the lock is on a
    # verified local FS and its token timestamp strictly precedes this host's boot time.
    live_pid_overrides: dict[str, object] = {
        "boot_id": _EARLIER_BOOT_ID,
        "pid": os.getpid(),
        "create_time": None,
        "start_ticks": None,
    }
    _write_owner_record(
        lock_path,
        _dead_owner_record(
            _earlier_boot_tok("reboot"),
            lock_name=lock_path.name,
            owner_overrides=live_pid_overrides,
        ),
    )
    if not ml._is_verified_local_filesystem(lock_path):
        # e.g., test suite running inside a container overlayfs root.
        monkeypatch.setattr(ml, "_is_verified_local_filesystem", _always_local_fs)
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True

    # Not provable: another machine id (a second machine with this host name), another
    # PID namespace, or a `boot:<seconds>` fallback on either side.
    for label, overrides in [
        ("reboot-other-machine", {**live_pid_overrides, "machine_id": "f" * 32}),
        ("reboot-other-pidns", {**live_pid_overrides, "pidns": "pid:[9999999999]"}),
        ("reboot-fallback", {**live_pid_overrides, "boot_id": "boot:1"}),
    ]:
        _write_owner_record(
            lock_path,
            _dead_owner_record(
                _earlier_boot_tok(label), lock_name=lock_path.name, owner_overrides=overrides
            ),
        )
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert _operator_release(lock_path) is True

    # Without a machine id on either side, a host name alone never qualifies.
    def no_machine_id() -> None:
        return None

    with monkeypatch.context() as m:
        m.setattr(ml, "_local_machine_id", no_machine_id)
        _write_owner_record(
            lock_path,
            _dead_owner_record(
                _earlier_boot_tok("reboot-unknown-machine"),
                lock_name=lock_path.name,
                owner_overrides={**live_pid_overrides, "machine_id": None},
            ),
        )
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert _operator_release(lock_path) is True

    # A generic host name is shared by unrelated machines, so it never qualifies.
    monkeypatch.setattr(platform, "node", lambda: "localhost")
    _write_owner_record(
        lock_path,
        _dead_owner_record(
            _earlier_boot_tok("reboot-generic-host"),
            lock_name=lock_path.name,
            owner_overrides={**live_pid_overrides, "host": "localhost"},
        ),
    )
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert _operator_release(lock_path) is True
    assert list(tmp_path.iterdir()) == []


_CONTAINER_PIDNS = "pid:[4026532305]"


@pytest.mark.parametrize(
    ("label", "platform_name", "local_pidns", "recorded_pidns", "expected"),
    [
        ("linux-initial", "linux", "pid:[4026531836]", "pid:[4026531836]", False),
        # A PID namespace does not outlive a boot: an equal number on another boot or host
        # is a coincidence, so a container never proves an earlier boot.
        ("linux-container", "linux", _CONTAINER_PIDNS, _CONTAINER_PIDNS, None),
        ("linux-recorded-in-container", "linux", "pid:[4026531836]", _CONTAINER_PIDNS, None),
        ("linux-reader-in-container", "linux", _CONTAINER_PIDNS, "pid:[4026531836]", None),
        ("linux-foreign-procfs", "linux", None, "pid:[4026531836]", None),
        ("linux-unrecorded", "linux", "pid:[4026531836]", None, None),
        ("macos-no-namespaces", "darwin", None, None, False),
    ],
)
def test_earlier_boot_rule_decision_table(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    platform_name: str,
    local_pidns: str | None,
    recorded_pidns: str | None,
    expected: bool | None,
) -> None:
    """Rule 6.2 proves an earlier boot only where PID namespaces mean the same across boots."""
    del label

    def probe_must_not_run(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("a boot mismatch is decided without probing the PID")

    def pidns(**_kwargs: bool) -> str | None:
        return local_pidns

    monkeypatch.setattr(sys, "platform", platform_name)
    monkeypatch.setattr(platform, "node", lambda: "worker-01.example")
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: "11111111-2222-4333-8444-555555555555")
    monkeypatch.setattr(ml, "_local_pidns", pidns)
    monkeypatch.setattr(ml, "_probe_local_pid", probe_must_not_run)
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _always_local_fs)
    monkeypatch.setattr(ml, "_get_current_boot_time_utc", lambda: 1_700_000_000.0)
    owner: dict[str, object] = {
        "pid": 4242,
        "host": "worker-01.example",
        "machine_id": "a" * 32,
        "boot_id": _EARLIER_BOOT_ID,
        "pidns": recorded_pidns,
        "timens": None,
        "create_time": None,
        "start_ticks": None,
    }
    assert (
        ml._probe_owner_liveness(owner, lock_path=tmp_path, token=_EARLIER_BOOT_TOKEN) is expected
    )


_LINUX_BOOT_ID = "0f1e2d3c-4b5a-4697-8a8b-9c0d1e2f3a4b"
_MACOS_BOOT_ID = _LINUX_BOOT_ID.upper()


@pytest.mark.parametrize(
    ("label", "platform_name", "local_boot_id", "recorded_boot_id", "expected"),
    [
        # Another boot in hyphenated RFC 4122 UUID form (any hex case) proves the owner dead.
        ("linux-other-boot", "linux", _LINUX_BOOT_ID, _EARLIER_BOOT_ID, False),
        ("linux-other-boot-upper", "linux", _LINUX_BOOT_ID, _EARLIER_BOOT_ID.upper(), False),
        (
            "macos-other-boot",
            "darwin",
            _MACOS_BOOT_ID,
            "A1B2C3D4-0000-4000-8000-00000000000F",
            False,
        ),
        ("macos-other-boot-lower", "darwin", _MACOS_BOOT_ID, _EARLIER_BOOT_ID, False),
        ("linux-reader-upper-case", "linux", _LINUX_BOOT_ID.upper(), _EARLIER_BOOT_ID, False),
        ("macos-reader-lower-case", "darwin", _LINUX_BOOT_ID, _EARLIER_BOOT_ID, False),
        # Same boot in opposite letter case normalizes equal and proceeds to PID probe.
        ("linux-same-boot-upper", "linux", _LINUX_BOOT_ID, _LINUX_BOOT_ID.upper(), "probe"),
        ("macos-same-boot-lower", "darwin", _MACOS_BOOT_ID, _LINUX_BOOT_ID, "probe"),
        # Non-RFC-4122 forms (no hyphens, braces, other prefixes, fallback) remain unknown.
        ("linux-no-hyphens", "linux", _LINUX_BOOT_ID, _LINUX_BOOT_ID.replace("-", ""), None),
        ("linux-braces", "linux", _LINUX_BOOT_ID, f"{{{_LINUX_BOOT_ID}}}", None),
        ("linux-other-prefix", "linux", _LINUX_BOOT_ID, "btime:1766150796", None),
        ("linux-boot-fallback", "linux", _LINUX_BOOT_ID, "boot:1766150796", None),
        ("macos-no-hyphens", "darwin", _MACOS_BOOT_ID, _MACOS_BOOT_ID.replace("-", ""), None),
    ],
)
def test_earlier_boot_rule_takes_only_rfc4122_boot_uuids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    platform_name: str,
    local_boot_id: str,
    recorded_boot_id: str,
    expected: bool | str | None,
) -> None:
    """
    Spec v1.0 Rule 6.2: exact boot IDs are case-insensitive hyphenated RFC 4122 UUIDs
    normalized `.lower()` before comparison; non-UUID forms (no hyphens, braces, fallback)
    fail closed as unknown.
    """
    del label
    probed: list[object] = []

    def record_probe(pid: object, **_kwargs: object) -> bool:
        probed.append(pid)
        return True

    linux = platform_name == "linux"

    def pidns(**_kwargs: bool) -> str | None:
        return ml._INITIAL_PIDNS if linux else None

    monkeypatch.setattr(sys, "platform", platform_name)
    monkeypatch.setattr(platform, "node", lambda: "worker-01.example")
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: local_boot_id)
    monkeypatch.setattr(ml, "_local_pidns", pidns)
    monkeypatch.setattr(ml, "_local_timens", lambda: ml._TIMENS_UNSUPPORTED if linux else None)
    monkeypatch.setattr(ml, "_probe_local_pid", record_probe)
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _always_local_fs)
    monkeypatch.setattr(ml, "_get_current_boot_time_utc", lambda: 1_700_000_000.0)
    owner: dict[str, object] = {
        "pid": 4242,
        "host": "worker-01.example",
        "machine_id": "a" * 32,
        "boot_id": recorded_boot_id,
        "pidns": ml._INITIAL_PIDNS if linux else None,
        "timens": None,
        "create_time": None,
        "start_ticks": None,
    }
    verdict = ml._probe_owner_liveness(owner, lock_path=tmp_path, token=_EARLIER_BOOT_TOKEN)
    if expected == "probe":
        assert verdict is True
        assert probed == [4242]
    else:
        assert verdict is expected
        assert probed == []


@pytest.mark.skipif(
    (ml._local_boot_id() or "boot:").startswith("boot:"), reason="needs an exact kernel boot id"
)
def test_this_boot_written_another_way_never_proves_a_live_owner_dead(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    This process's own record is alive in either RFC 4122 hex case, unknown in any non-UUID
    form, and dead only for a different RFC 4122 UUID with an earlier-boot token on local FS.
    """
    current = ml._local_boot_id()
    assert isinstance(current, str)
    assert ml._is_exact_boot_id(current), current
    if sys.platform.startswith("linux"):

        def initial_pidns(**_kwargs: bool) -> str:
            return ml._INITIAL_PIDNS

        monkeypatch.setattr(ml, "_local_pidns", initial_pidns)
    # A known machine id and a specific host name, so that only the boot id decides.
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(platform, "node", lambda: "worker-01.example")
    if not ml._is_verified_local_filesystem(tmp_path):
        monkeypatch.setattr(ml, "_is_verified_local_filesystem", _always_local_fs)
    owner = ml._build_owner_identity()
    assert owner["boot_id"] == current
    assert ml._probe_owner_liveness(owner, lock_path=tmp_path, token=_EARLIER_BOOT_TOKEN) is True
    # Case-only rewrite still matches the current boot and probes alive.
    assert (
        ml._probe_owner_liveness(
            {**owner, "boot_id": current.swapcase()},
            lock_path=tmp_path,
            token=_EARLIER_BOOT_TOKEN,
        )
        is True
    )
    non_uuid_rewrites = {
        current.replace("-", ""),
        f"{{{current}}}",
        "btime:1766150796",
    } - {current}
    for rewritten in sorted(non_uuid_rewrites):
        assert (
            ml._probe_owner_liveness(
                {**owner, "boot_id": rewritten},
                lock_path=tmp_path,
                token=_EARLIER_BOOT_TOKEN,
            )
            is None
        ), rewritten
    # Another boot in RFC 4122 UUID form (either case) proves that the owner exited when the token
    # precedes this boot on a verified local filesystem.
    other = "00000000-0000-4000-8000-000000000000"
    assert (
        ml._probe_owner_liveness(
            {**owner, "boot_id": other}, lock_path=tmp_path, token=_EARLIER_BOOT_TOKEN
        )
        is False
    )
    assert (
        ml._probe_owner_liveness(
            {**owner, "boot_id": other.upper()}, lock_path=tmp_path, token=_EARLIER_BOOT_TOKEN
        )
        is False
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no exact boot id")
def test_local_boot_id_is_in_the_canonical_form_rule_6_2_takes() -> None:
    """The writer records this platform's boot id in the form the reader takes as exact."""
    current = ml._local_boot_id()
    if current is None or current.startswith("boot:"):
        pytest.skip(f"no exact kernel boot id here: {current!r}")
    assert ml._is_exact_boot_id(current), current


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("worker-01.example", True),
        ("", False),
        ("localhost", False),
        ("LOCALHOST.localdomain", False),
        ("localhost6.localdomain6", False),
        ("(none)", False),
        ("(NONE)", False),
    ],
)
def test_earlier_boot_rule_needs_a_specific_host_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str, expected: bool
) -> None:
    """
    Review N5: an empty host, and the generic names that unrelated machines share (among
    them `(none)`, the kernel's default node name), never prove an earlier boot.
    """
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _always_local_fs)
    monkeypatch.setattr(ml, "_get_current_boot_time_utc", lambda: 1_700_000_000.0)
    assert (
        ml._is_earlier_boot_of_this_machine(
            host,
            "a" * 32,
            ml._INITIAL_PIDNS,
            _EARLIER_BOOT_ID,
            _LINUX_BOOT_ID,
            lock_path=tmp_path,
            token=_EARLIER_BOOT_TOKEN,
        )
        is expected
    )

    def probe_must_not_run(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("a boot mismatch is decided without probing the PID")

    def initial_pidns(**_kwargs: bool) -> str:
        return ml._INITIAL_PIDNS

    monkeypatch.setattr(platform, "node", lambda: host)
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: _LINUX_BOOT_ID)
    monkeypatch.setattr(ml, "_local_pidns", initial_pidns)
    monkeypatch.setattr(ml, "_probe_local_pid", probe_must_not_run)
    owner: dict[str, object] = {
        "pid": 4242,
        "host": host,
        "machine_id": "a" * 32,
        "boot_id": _EARLIER_BOOT_ID,
        "pidns": ml._INITIAL_PIDNS,
        "timens": None,
        "create_time": None,
        "start_ticks": None,
    }
    assert ml._probe_owner_liveness(owner, lock_path=tmp_path, token=_EARLIER_BOOT_TOKEN) is (
        False if expected else None
    )


def test_container_still_reclaims_a_dead_owner_of_its_own_boot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In a non-initial PID namespace, the same boot's owners are still probed and reclaimed."""
    probed: list[object] = []

    def record_probe(pid: object, **_kwargs: object) -> bool:
        probed.append(pid)
        return False

    def pidns(**_kwargs: bool) -> str:
        return _CONTAINER_PIDNS

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "node", lambda: "worker-01.example")
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: _EARLIER_BOOT_ID)
    monkeypatch.setattr(ml, "_local_pidns", pidns)
    monkeypatch.setattr(ml, "_local_timens", lambda: "time:[4026531834]")
    monkeypatch.setattr(ml, "_probe_local_pid", record_probe)
    owner: dict[str, object] = {
        "pid": 4242,
        "host": "worker-01.example",
        "machine_id": "a" * 32,
        "boot_id": _EARLIER_BOOT_ID,
        "pidns": _CONTAINER_PIDNS,
        "timens": "time:[4026531834]",
        "create_time": None,
        "start_ticks": None,
    }
    assert ml._probe_owner_liveness(owner) is False
    assert probed == [4242]


# Real kernel namespaces for rule 6.2. The driver stands in for one container image (a fixed
# host name and a machine id baked into the image) and runs either as PID 1 of a fresh PID
# namespace or in the initial one. Each contender runs in its own mount namespace, where a
# bind mount over `boot_id` makes it look like a host that booted separately (or, with
# `other-machine`, a container that reads another image's machine id).
# The holder publishes its token under a temporary name and renames it onto `ready`, so the
# driver, which waits only for `ready` to exist, never reads it half-written (review N2).
_NS_HOLDER_SCRIPT = (
    "import os, sys, time\n"
    "from pathlib import Path\n"
    "from strif import acquire_mkdir_lock\n"
    "lock, ready, go = (Path(arg) for arg in sys.argv[1:4])\n"
    "lease = acquire_mkdir_lock(lock, timeout=5.0)\n"
    "partial = ready.with_name(ready.name + '.partial')\n"
    "partial.write_text(lease.token, encoding='utf-8')\n"
    "os.replace(partial, ready)\n"
    "deadline = time.monotonic() + 60.0\n"
    "while not go.exists() and time.monotonic() < deadline:\n"
    "    time.sleep(0.01)\n"
    "print('released' if lease.release() else 'lost', flush=True)\n"
)

_NS_CONTENDER_SCRIPT = (
    "import json, subprocess, sys\n"
    "from pathlib import Path\n"
    "lock, boot, mid = Path(sys.argv[1]), sys.argv[2], sys.argv[3]\n"
    "trust_bind_boot = len(sys.argv) > 4 and sys.argv[4] == '1'\n"
    "for value, target in ((boot, '/proc/sys/kernel/random/boot_id'), (mid, '/etc/machine-id')):\n"
    "    if value != '-':\n"
    "        view = lock.parent / f'{lock.name}.view-{Path(target).name}'\n"
    "        view.write_text(value + '\\n', encoding='ascii')\n"
    "        try:\n"
    "            subprocess.run(['mount', '--bind', str(view), target], check=True,\n"
    "                           capture_output=True)\n"
    "        except (OSError, subprocess.CalledProcessError) as exc:\n"
    "            print(repr(exc), file=sys.stderr)\n"
    "            sys.exit(77)\n"
    "import time\n"
    "import strif.mkdir_locking as ml\n"
    "if trust_bind_boot:\n"
    "    ml._linux_boot_id_is_authentic = lambda _path: True\n"
    "    ml._get_current_boot_time_utc = lambda: time.time() + 120.0\n"
    "from strif import LockTimeoutError, acquire_mkdir_lock\n"
    "try:\n"
    "    acquire_mkdir_lock(lock, timeout=1.0, poll_interval=0.02).release()\n"
    "    result = 'acquired'\n"
    "except LockTimeoutError:\n"
    "    result = 'timeout'\n"
    "print(json.dumps({'result': result, 'boot_id': ml._local_boot_id(),\n"
    "                  'pidns': ml._local_pidns(), 'machine_id': ml._local_machine_id()}))\n"
)

_NS_DRIVER_SCRIPT = (
    "import json, os, socket, subprocess, sys, time\n"
    "from pathlib import Path\n"
    "work, holder_src, contender_src = Path(sys.argv[1]), sys.argv[2], sys.argv[3]\n"
    "def setup_failed(why):\n"
    "    print(why, file=sys.stderr)\n"
    "    sys.exit(77)\n"
    "try:\n"
    "    socket.sethostname('strif-ns-worker')\n"
    "    baked = work / 'baked-machine-id'\n"
    "    baked.write_text('0123456789abcdef0123456789abcdef\\n', encoding='ascii')\n"
    "    subprocess.run(['mount', '--bind', str(baked), '/etc/machine-id'], check=True,\n"
    "                   capture_output=True)\n"
    "except (OSError, subprocess.CalledProcessError) as exc:\n"
    "    setup_failed(repr(exc))\n"
    "import strif.mkdir_locking as ml\n"
    "from strif import release_mkdir_lock\n"
    "out = {'pidns': ml._local_pidns(), 'boot_id': ml._local_boot_id()}\n"
    "for name in sys.argv[4:]:\n"
    "    lock, ready, go = (work / f'{name}{ext}' for ext in ('.lock', '.ready', '.go'))\n"
    "    holder = subprocess.Popen([sys.executable, '-c', holder_src, str(lock), str(ready),\n"
    "                               str(go)], stdout=subprocess.PIPE, text=True)\n"
    "    deadline = time.monotonic() + 30.0\n"
    "    while not ready.exists() and holder.poll() is None and time.monotonic() < deadline:\n"
    "        time.sleep(0.01)\n"
    "    token = ready.read_text(encoding='utf-8')\n"
    "    _record = json.loads((lock / f'owner-{token}.json').read_text(encoding='utf-8'))\n"
    "    live = name.startswith('live')\n"
    "    if not live:\n"
    "        holder.kill()\n"
    "        holder.wait()\n"
    "    boot = '11111111-2222-4333-8444-555555555555' if ('reboot' in name or 'bind-boot' in name) else '-'\n"
    "    trust_bind = '1' if 'reboot' in name else '0'\n"
    "    mid = 'fedcba9876543210fedcba9876543210' if 'other-machine' in name else '-'\n"
    "    c = subprocess.run(['unshare', '--mount', sys.executable, '-c',\n"
    "                        contender_src, str(lock), boot, mid, trust_bind],\n"
    "                       capture_output=True, text=True, timeout=60.0)\n"
    "    if c.returncode == 77 or c.stderr.startswith('unshare:'):\n"
    "        setup_failed(c.stderr)\n"
    "    entry = {'contender': json.loads(c.stdout) if c.returncode == 0 else c.stderr}\n"
    "    if live:\n"
    "        go.write_text('', encoding='utf-8')\n"
    "        entry['holder'] = holder.communicate(timeout=60.0)[0].strip()\n"
    "    else:\n"
    "        entry['operator_release'] = release_mkdir_lock(lock, token=token)\n"
    "    out[name] = entry\n"
    "print(json.dumps(out), flush=True)\n"
)


_REQUIRE_NAMESPACES_ENV = "STRIF_REQUIRE_NAMESPACE_TESTS"


def _skip_namespace_test(reason: str) -> NoReturn:
    """
    Skip a real-namespace test, or fail it where the environment asks for these tests to
    run (CI sets `STRIF_REQUIRE_NAMESPACE_TESTS=1` on its Linux jobs, review N3).
    """
    if os.environ.get(_REQUIRE_NAMESPACES_ENV):
        pytest.fail(f"{_REQUIRE_NAMESPACES_ENV} is set, but {reason}")
    pytest.skip(reason)


def _run_namespace_scenarios(
    work: Path, *, fresh_pidns: bool, scenarios: list[str]
) -> dict[str, Any]:
    """Run the namespace driver under `unshare`, skipping where namespaces are not permitted."""
    if shutil.which("unshare") is None or shutil.which("mount") is None:
        _skip_namespace_test("needs util-linux unshare and mount")
    cmd = ["unshare", "--mount", "--uts"]
    if os.geteuid() != 0:
        cmd.append("--map-root-user")
    if fresh_pidns:
        cmd += ["--pid", "--fork", "--mount-proc"]
    probe = subprocess.run([*cmd, "true"], capture_output=True, text=True, timeout=60.0)
    if probe.returncode != 0:
        _skip_namespace_test(f"namespaces not permitted here: {probe.stderr.strip()}")
    work.mkdir()
    proc = subprocess.run(
        [
            *cmd,
            sys.executable,
            "-c",
            _NS_DRIVER_SCRIPT,
            str(work),
            _NS_HOLDER_SCRIPT,
            _NS_CONTENDER_SCRIPT,
            *scenarios,
        ],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=240.0,
    )
    if proc.returncode == 77:
        _skip_namespace_test(f"namespace setup not permitted here: {proc.stderr.strip()[-300:]}")
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    return cast("dict[str, Any]", json.loads(proc.stdout))


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux PID namespaces")
def test_container_never_proves_an_earlier_boot_from_its_pid_namespace(tmp_path: Path) -> None:
    """
    Review M1, reproduced with real namespaces: containers built from one image share a host
    name and a machine id, and a fresh PID namespace's number can repeat on another host.
    A contender that sees the holder's PID-namespace number with another boot id must not
    take the lock of a live holder, nor reclaim a dead one's.
    """
    out = _run_namespace_scenarios(
        tmp_path / "container",
        fresh_pidns=True,
        scenarios=["live-reboot", "dead-reboot", "dead-other-machine"],
    )
    assert out["pidns"] != ml._INITIAL_PIDNS, out
    live = out["live-reboot"]
    # The contender shares the holder's PID-namespace number, host name, and machine id,
    # and differs only in its boot id: what a second host from the same image looks like.
    assert live["contender"]["pidns"] == out["pidns"], out
    assert live["contender"]["boot_id"] != out["boot_id"], out
    assert live["contender"]["result"] == "timeout", out
    assert live["holder"] == "released", out
    # After a real reboot a container cannot tell either: an operator releases the lock.
    assert out["dead-reboot"]["contender"]["result"] == "timeout", out
    assert out["dead-reboot"]["operator_release"] is True, out
    # Processes that share a PID namespace but read different machine ids (a pod that
    # shares its PID namespace) cannot reclaim each other's dead locks: fail closed.
    other = out["dead-other-machine"]
    assert other["contender"]["machine_id"] != live["contender"]["machine_id"], out
    assert other["contender"]["result"] == "timeout", out
    assert other["operator_release"] is True, out


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux PID namespaces")
def test_initial_pid_namespace_still_reclaims_an_earlier_boot_owner(tmp_path: Path) -> None:
    """In the initial PID namespace the same driver reclaims a dead owner of an earlier boot."""
    if ml._local_pidns() != ml._INITIAL_PIDNS:
        _skip_namespace_test("the test process does not run in the initial PID namespace")
    if not ml._is_verified_local_filesystem(tmp_path):
        pytest.skip("earlier-boot reclaim fails closed off verified local filesystems (Q3)")
    out = _run_namespace_scenarios(
        tmp_path / "host",
        fresh_pidns=False,
        scenarios=["dead-reboot", "live-same-boot", "dead-bind-boot"],
    )
    assert out["pidns"] == ml._INITIAL_PIDNS, out
    assert out["dead-reboot"]["contender"]["result"] == "acquired", out
    assert out["dead-reboot"]["operator_release"] is False, out
    assert out["live-same-boot"]["contender"]["result"] == "timeout", out
    assert out["live-same-boot"]["holder"] == "released", out
    # A real bind mount over /proc/sys/kernel/random/boot_id (unmocked) fails closed even in
    # the initial PID namespace: _local_boot_id() returns None and the dead lock is not reclaimed.
    assert out["dead-bind-boot"]["contender"]["boot_id"] is None, out
    assert out["dead-bind-boot"]["contender"]["result"] == "timeout", out
    assert out["dead-bind-boot"]["operator_release"] is True, out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission semantics")
def test_waiter_fails_fast_when_it_would_shut_out_another_users_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Waiting on another user's lock is refused unless that user can write into `.locktmp/`."""
    lock_path = tmp_path / "shut_out.lock"
    holder = acquire_mkdir_lock(lock_path)
    real_inspect = ml._inspect_lock_path

    def other_users_lock(path: Path, **kwargs: Any) -> _LockInspection:
        insp = real_inspect(path, **kwargs)
        if path == lock_path and insp.kind == "valid":
            return dataclasses.replace(insp, uid=insp.uid + 1)
        return insp

    monkeypatch.setattr(ml, "_inspect_lock_path", other_users_lock)
    # NFSv4 exposes a synthetic `system.nfs4_acl` xattr on every directory, which intentionally
    # disables the POSIX mode-only shutout heuristic; isolate pure POSIX mode bits here.
    if hasattr(os, "listxattr"):

        def _no_xattrs(*_a: Any, **_kw: Any) -> list[str]:
            return []

        monkeypatch.setattr(os, "listxattr", _no_xattrs)
    old_umask = os.umask(0o022)
    try:
        # A private (0755) .locktmp/ would stop the holder from publishing its guard.
        start = time.monotonic()
        with pytest.raises(PermissionError, match="who could not release it"):
            acquire_mkdir_lock(lock_path, timeout=30.0)
        assert time.monotonic() - start < 5.0
        assert not _locktmp(lock_path).exists()
        # Shared-group setup: .locktmp/ is group-writable with the lock's group, so wait.
        os.umask(0o002)
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.1, poll_interval=0.01)
    finally:
        os.umask(old_umask)
    monkeypatch.undo()
    assert holder.release() is True
    assert list(tmp_path.iterdir()) == []


def test_same_named_machine_never_takes_a_live_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second machine with this host name (another boot and machine id) waits."""
    lock_path = tmp_path / "twin.lock"
    holder = acquire_mkdir_lock(lock_path)

    def other_boot() -> str:
        return "11111111-2222-3333-4444-555555555555"

    def other_machine() -> str:
        return "f" * 32

    monkeypatch.setattr(ml, "_local_boot_id", other_boot)
    monkeypatch.setattr(ml, "_local_machine_id", other_machine)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.2)
    monkeypatch.undo()
    assert holder.release() is True
    assert list(tmp_path.iterdir()) == []


def test_windows_scopes_pid_probes_by_machine_id_not_by_boot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows has no exact boot id: a known, equal machine id scopes `(pid, create_time)`."""
    probed: list[object] = []

    def record_probe(pid: object, **_kwargs: object) -> bool:
        probed.append(pid)
        return False

    def machine_a() -> str:
        return "a" * 32

    def no_machine_id() -> None:
        return None

    def no_pidns(**_kwargs: bool) -> None:
        return None

    def current_boot() -> str:
        return "boot:2000000000"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ml, "_local_machine_id", machine_a)
    monkeypatch.setattr(ml, "_local_pidns", no_pidns)
    monkeypatch.setattr(ml, "_local_boot_id", current_boot)
    monkeypatch.setattr(ml, "_probe_local_pid", record_probe)
    owner: dict[str, object] = {
        "pid": 1234,
        "host": platform.node(),
        "machine_id": "a" * 32,
        "boot_id": "boot:1000",  # an earlier boot, or the same boot across a clock step
        "pidns": None,
        "timens": None,
        "create_time": 5.0,
        "start_ticks": None,
    }
    assert ml._probe_owner_liveness(owner) is False
    assert probed == [1234]
    # Another machine with this host name, or an unknown machine id: unknown, no probe.
    assert ml._probe_owner_liveness({**owner, "machine_id": "b" * 32}) is None
    assert ml._probe_owner_liveness({**owner, "machine_id": None}) is None
    monkeypatch.setattr(ml, "_local_machine_id", no_machine_id)
    assert ml._probe_owner_liveness({**owner, "machine_id": None}) is None
    assert probed == [1234]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows liveness rule")
def test_windows_reclaims_a_dead_owner_recorded_under_another_boot_estimate(
    tmp_path: Path,
) -> None:
    """A dead owner whose `boot:<seconds>` differs (a reboot or a clock step) is reclaimed."""
    assert ml._local_machine_id() is not None
    lock_path = tmp_path / "winboot.lock"
    _write_owner_record(
        lock_path,
        _dead_owner_record(
            _tok("win-other-boot"), lock_name=lock_path.name, owner_overrides={"boot_id": "boot:1"}
        ),
    )
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True
    # A live PID with no recorded creation time is never reclaimed.
    _write_owner_record(
        lock_path,
        _dead_owner_record(
            _tok("win-live"),
            lock_name=lock_path.name,
            owner_overrides={"boot_id": "boot:1", "pid": os.getpid(), "create_time": None},
        ),
    )
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert _operator_release(lock_path) is True


def _independent_platform_machine_id() -> bytes | None:
    """
    The platform identifier read the way an administrator would, without `mkdir_locking`, to
    pin the exact form a second implementation must reproduce.
    """
    if sys.platform == "darwin":
        out = subprocess.run(
            ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
            capture_output=True,
            text=True,
            check=True,
            timeout=60.0,
        ).stdout
        found = re.search(r'"IOPlatformUUID" = "([^"]+)"', out)
        return found.group(1).encode("ascii") if found else None
    if sys.platform == "win32":
        out = subprocess.run(
            [
                "reg",
                "query",
                r"HKLM\SOFTWARE\Microsoft\Cryptography",
                "/v",
                "MachineGuid",
                "/reg:64",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60.0,
        ).stdout
        found = re.search(r"MachineGuid\s+REG_SZ\s+(\S+)", out)
        return found.group(1).encode("utf-8") if found else None
    if sys.platform.startswith("linux"):
        for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                value = Path(path).read_text(encoding="ascii").strip()
            except (OSError, UnicodeDecodeError):
                continue
            if re.fullmatch(r"[0-9a-f]{32}", value) and value != "0" * 32:
                return value.encode("ascii")
    return None


def test_machine_id_is_a_keyed_hash_of_the_platform_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`owner.machine_id` is the pinned HMAC derivation, never the raw machine id."""
    # The derivation the reference specifies, pinned for other implementations.
    assert ml._hash_machine_id(b"0123456789abcdef0123456789abcdef") == (
        "5a9a182042c56695cf713a69f79b8cd2"
    )
    assert ml._hash_machine_id(b"B5C3A1E2-7F4D-4E21-9A6B-3C8D2E1F0A9B") == (
        "fd8f00f2013789e0b3f44fe997729a41"
    )

    # Linux: an uninitialized /etc/machine-id falls back to the D-Bus copy; none is null.
    etc_id = tmp_path / "etc-machine-id"
    dbus_id = tmp_path / "dbus-machine-id"
    etc_id.write_text("uninitialized\n", encoding="ascii")
    dbus_id.write_text("0123456789abcdef0123456789abcdef\n", encoding="ascii")
    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "linux")
        m.setattr(ml, "_LINUX_MACHINE_ID_PATHS", (str(etc_id), str(dbus_id)))
        assert ml._platform_machine_id() == b"0123456789abcdef0123456789abcdef"
        etc_id.write_text("0" * 32 + "\n", encoding="ascii")
        dbus_id.unlink()
        assert ml._platform_machine_id() is None

    raw = ml._platform_machine_id()
    if sys.platform in {"darwin", "win32"}:
        assert raw is not None
    # The form is pinned against an independent reader: an uppercase hyphenated UUID from
    # `ioreg` on macOS, the `MachineGuid` string from `reg query` on Windows, and the
    # stripped `/etc/machine-id` (else the D-Bus copy) on Linux.
    assert raw == _independent_platform_machine_id()
    if sys.platform == "darwin":
        assert raw is not None
        assert re.fullmatch(rb"[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}", raw)
    if raw is None:
        assert ml._local_machine_id() is None
        return
    lock_path = tmp_path / "mid.lock"
    with mkdir_lock(lock_path) as lease:
        text = _owner_file(lock_path, lease.token).read_text(encoding="utf-8")
    assert raw.decode("utf-8").lower() not in text.lower()
    assert json.loads(text)["owner"]["machine_id"] == ml._hash_machine_id(raw)


def test_text_grammar_is_a_fixed_list_of_code_points() -> None:
    """The text and lock-name rule never depends on the interpreter's Unicode database."""
    forbidden = {
        *range(0x00, 0x20),
        *range(0x7F, 0xA0),
        *range(0xD800, 0xE000),
        0x061C,
        0x200E,
        0x200F,
        0x2028,
        0x2029,
        *range(0x202A, 0x202F),
        *range(0x2066, 0x206A),
    }
    every_code_point = "".join(chr(cp) for cp in range(0x110000))
    assert {ord(c) for c in ml._FORBIDDEN_TEXT_RE.findall(every_code_point)} == forbidden
    for cp in (0x00, 0x7F, 0x85, 0xD800, 0x061C, 0x2028, 0x202E, 0x2069):
        assert not ml._is_text_field(f"a{chr(cp)}b", allow_empty=False)
    # Unassigned, private-use, and newly assigned characters, and non-ASCII spaces, are text.
    for cp in (0x00A0, 0x0378, 0x200B, 0x3000, 0xE000, 0x1FAE9, 0x10FFFF):
        assert ml._is_text_field(f"a{chr(cp)}b", allow_empty=False)
    assert ml._is_text_field("x" * 255, allow_empty=False)
    assert not ml._is_text_field("x" * 256, allow_empty=False)
    assert ml._is_valid_lock_name("\u00e9t\u00e9-\U0001fae9.lock")


def test_record_is_durable_before_the_commit_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default `fsync=True` flushes record (and dir on POSIX) before commit; `fsync=False` opts out."""
    lock_path = tmp_path / "durable.lock"
    events: list[str] = []
    real_flush = ml._fsync_if_supported
    real_rename = os.rename

    def spy_flush(fd: int) -> None:
        events.append("flush-dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "flush-file")
        real_flush(fd)

    def spy_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_path:
            events.append("commit")
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(ml, "_fsync_if_supported", spy_flush)
    monkeypatch.setattr(os, "rename", spy_rename)
    # Default fsync=True flushes owner file (and stage dir on POSIX) strictly before commit.
    with mkdir_lock(lock_path):
        pass
    expected = (
        ["flush-file", "commit"]
        if sys.platform == "win32"
        else ["flush-file", "flush-dir", "commit"]
    )
    assert events == expected

    # Explicit opt-out fsync=False performs zero fsync calls before commit.
    events.clear()
    with mkdir_lock(lock_path, fsync=False):
        pass
    assert events == ["commit"]

    # Under fsync=True, a filesystem without flush support still locks; a failed flush fails acquire.
    def unsupported_fsync(_fd: int) -> None:
        raise OSError(errno.EINVAL, "fsync not supported")

    def failing_flush(_fd: int) -> None:
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(ml, "_fsync_if_supported", real_flush)
    if sys.platform != "win32":
        monkeypatch.setattr(os, "fsync", unsupported_fsync)
        with mkdir_lock(lock_path, fsync=True):
            pass
    monkeypatch.setattr(ml, "_fsync_if_supported", failing_flush)
    with pytest.raises(OSError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0, fsync=True)
    assert exc_info.value.errno == errno.EIO
    assert list(tmp_path.iterdir()) == []


def _raising_fsync(code: int) -> Callable[[int], None]:
    def fsync(_fd: int) -> None:
        raise OSError(code, os.strerror(code))

    return fsync


def test_flush_ignores_only_filesystems_that_cannot_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Only errors that mean "flushing is not supported" are ignored. On Windows `os.fsync()`
    is the C runtime's `_commit()`, which turns every `FlushFileBuffers` failure into
    `EBADF`, so the flush calls `FlushFileBuffers` and lets its Win32 error decide.
    """
    fd = os.open(tmp_path / "record", os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        monkeypatch.setattr(sys, "platform", "linux")
        for code in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS):
            monkeypatch.setattr(os, "fsync", _raising_fsync(code))
            ml._fsync_if_supported(fd)
        for code in (errno.EIO, errno.EBADF):
            monkeypatch.setattr(os, "fsync", _raising_fsync(code))
            with pytest.raises(OSError) as exc_info:
                ml._fsync_if_supported(fd)
            assert exc_info.value.errno == code

        # Windows: `os.fsync()` now raises what `_commit()` raises for every failed flush.
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(os, "fsync", _raising_fsync(errno.EBADF))
        win_handle = 0x0000_0001_0000_0042
        flushed: list[int] = []
        flush_error = [0]
        last_error = [0]

        def flush_file_buffers(handle: int) -> int:
            flushed.append(handle)
            last_error[0] = flush_error[0]
            return 0 if flush_error[0] else 1

        def set_last_error(code: int) -> None:
            last_error[0] = code

        fake_k32 = SimpleNamespace(FlushFileBuffers=flush_file_buffers)
        monkeypatch.setattr(ml, "_win_kernel32", lambda: fake_k32)
        monkeypatch.setattr(ctypes, "set_last_error", set_last_error, raising=False)
        monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error[0], raising=False)

        def get_osfhandle(_fd: int) -> int:
            return win_handle

        monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(get_osfhandle=get_osfhandle))
        ml._fsync_if_supported(fd)
        assert flushed == [win_handle]
        # ERROR_INVALID_FUNCTION and ERROR_NOT_SUPPORTED: the volume does not flush.
        for code in (1, 50):
            flush_error[0] = code
            ml._fsync_if_supported(fd)
        # ERROR_ACCESS_DENIED and ERROR_IO_DEVICE: a real failure fails the acquisition.
        for code in (5, 1117):
            flush_error[0] = code
            with pytest.raises(OSError, match="FlushFileBuffers failed") as exc_info:
                ml._fsync_if_supported(fd)
            if os.name == "nt":
                assert exc_info.value.winerror == code
        # Without `msvcrt` (or `ctypes`), `os.fsync()` decides, and any failure fails.
        monkeypatch.setitem(sys.modules, "msvcrt", None)
        with pytest.raises(OSError) as exc_info:
            ml._fsync_if_supported(fd)
        assert exc_info.value.errno == errno.EBADF
    finally:
        os.close(fd)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows FlushFileBuffers")
def test_windows_flushes_a_real_file_through_flush_file_buffers(tmp_path: Path) -> None:
    fd = os.open(tmp_path / "record", os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        os.write(fd, b"{}")
        assert ml._win_flush_file_buffers(fd) is True
    finally:
        os.close(fd)


def test_failed_acquisition_that_may_hold_the_lock_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """When the cleanup cannot undo a possible commit, the error names the token to release."""
    lock_path = tmp_path / "note.lock"
    real_rename = os.rename

    def commit_then_eio(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        real_rename(src, dst, *args, **kwargs)
        if Path(dst) == lock_path:
            raise OSError(errno.EIO, "I/O error after the commit")

    def failing_release(*_args: object, **_kwargs: object) -> bool:
        raise OSError(errno.EIO, "I/O error on release")

    monkeypatch.setattr(os, "rename", commit_then_eio)
    monkeypatch.setattr(ml, "_retire_lock", failing_release)
    monkeypatch.setattr(ml, "_RECONCILE_POLL_S", 0.0)
    with (
        caplog.at_level(logging.WARNING, logger="strif.mkdir_locking"),
        pytest.raises(OSError) as exc_info,
    ):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    token = json.loads(_only_owner_file(lock_path).read_text(encoding="utf-8"))["token"]
    notes = getattr(exc_info.value, "__notes__", [])
    assert any(token in note and "release_mkdir_lock(" in note for note in notes)
    assert any(token in rec.getMessage() for rec in caplog.records)
    monkeypatch.undo()
    assert release_mkdir_lock(lock_path, token=token) is True
    assert list(tmp_path.iterdir()) == []


def test_regular_file_at_lock_path_fails_without_release_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rename onto a non-directory cannot have committed, so no cleanup release runs."""
    lock_path = tmp_path / "file.lock"
    lock_path.write_text("not a lock", encoding="utf-8")
    calls: list[object] = []
    real_release = ml._retire_lock

    def counting_release(*args: Any, **kwargs: Any) -> bool:
        calls.append(args)
        return real_release(*args, **kwargs)

    monkeypatch.setattr(ml, "_retire_lock", counting_release)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert calls == []
    assert lock_path.read_text(encoding="utf-8") == "not a lock"
    assert sorted(p.name for p in tmp_path.iterdir()) == [lock_path.name]


def test_early_release_inside_the_with_block_ends_it_cleanly(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`release()` inside `with mkdir_lock()` ends the critical section; the exit skips it."""
    lock_path = tmp_path / "early.lock"
    with mkdir_lock(lock_path) as lease:
        assert lease.released is False
        assert lease.release() is True
        assert lease.released is True
        assert not lock_path.exists()
        assert lease.release() is False
    assert list(tmp_path.iterdir()) == []

    with (
        caplog.at_level(logging.WARNING, logger="strif.mkdir_locking"),
        pytest.raises(ValueError, match="body"),
        mkdir_lock(lock_path) as lease,
    ):
        assert lease.release() is True
        raise ValueError("body")
    assert not caplog.records
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission semantics")
def test_root_holder_is_never_shut_out_of_a_waiters_locktmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Root can write into any `.locktmp/`, so a waiter on root's lock may wait."""
    if hasattr(os, "listxattr"):

        def _no_xattrs(*_a: Any, **_kw: Any) -> list[str]:
            return []

        monkeypatch.setattr(os, "listxattr", _no_xattrs)
    lock_path = tmp_path / "root.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    os.chmod(locktmp, 0o755)
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        os.chown(locktmp, 12345, 12345)  # a waiter that is not root
    own_uid = os.lstat(locktmp).st_uid
    other_user = ml._LockInspection(kind="valid", uid=own_uid + 1)
    assert ml._locktmp_shuts_out_holder(lock_path, other_user) is True
    root = ml._LockInspection(kind="valid", uid=0)
    assert ml._locktmp_shuts_out_holder(lock_path, root) is False


def test_public_function_signatures_and_trimmed_exports() -> None:
    """
    Public signatures reflect the v1.0 protocol: token-bound `release_mkdir_lock(lock_path, token)`,
    default `fsync=True` on `acquire_mkdir_lock`/`mkdir_lock`, no `instance_id`, and protocol
    constants live on `strif.mkdir_locking` rather than top-level `strif`.
    """
    assert list(inspect.signature(release_mkdir_lock).parameters) == [
        "lock_path",
        "token",
    ]
    expected_acquire_params = [
        "lock_path",
        "timeout",
        "poll_interval",
        "reclaim_dead",
        "make_parents",
        "fsync",
    ]
    assert list(inspect.signature(acquire_mkdir_lock).parameters) == expected_acquire_params
    assert list(inspect.signature(mkdir_lock).parameters) == expected_acquire_params
    assert inspect.signature(acquire_mkdir_lock).parameters["fsync"].default is True
    assert inspect.signature(mkdir_lock).parameters["fsync"].default is True
    for absent in (
        "LOCK_QUARANTINE_RETENTION_S",
        "LOCK_INFO_FILE_NAME",
        "LOCK_INSTANCE_ID_ENV",
        "LOCK_OWNER_FILE_PREFIX",
        "LOCK_FORMAT_VERSION",
        "DEFAULT_LOCK_TIMEOUT_S",
        "DEFAULT_LOCK_POLL_INTERVAL_S",
    ):
        assert not hasattr(strif, absent)
    assert not hasattr(ml, "LOCK_INFO_FILE_NAME")
    assert not hasattr(ml, "LOCK_INSTANCE_ID_ENV")
    assert ml.LOCK_OWNER_FILE_PREFIX == "owner-"
    assert ml.LOCK_FORMAT_VERSION == "mkdir_lock/v1.0"


#
# ---- Astra regression probes & mkdir_lock/v1.0 adversarial guards ----


_ASTRA_FORK_COLLISION_SCRIPT = """
import json, os, sys
from pathlib import Path
import strif.mkdir_locking as ml

root = Path(sys.argv[1])
results = []
for mode in ("direct", "context_normal", "context_exception"):
    for collide in (False, True):
        path = root / f"{mode}_{int(collide)}.lock"
        cm = None
        if mode == "direct":
            lease = ml.acquire_mkdir_lock(path, timeout=0, reclaim_dead=False)
        else:
            cm = ml.mkdir_lock(path, timeout=0, reclaim_dead=False)
            lease = cm.__enter__()
        parent_pid = os.getpid()
        read_fd, write_fd = os.pipe()
        child = os.fork()
        if child == 0:
            os.close(read_fd)
            if collide:
                os.getpid = lambda pid=parent_pid: pid
            try:
                if mode == "direct":
                    outcome = {"result": lease.release()}
                elif mode == "context_normal":
                    assert cm is not None
                    outcome = {"result": cm.__exit__(None, None, None)}
                else:
                    assert cm is not None
                    err = RuntimeError("body error")
                    outcome = {"result": cm.__exit__(RuntimeError, err, None)}
            except Exception as exc:
                outcome = {"error": type(exc).__name__}
            os.write(write_fd, json.dumps(outcome).encode())
            os.close(write_fd)
            os._exit(0)
        os.close(write_fd)
        outcome = json.loads(os.read(read_fd, 4096))
        os.close(read_fd)
        _, status = os.waitpid(child, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        still_held = (path / f"owner-{lease.token}.json").is_file()
        successor_blocked = False
        try:
            ml.acquire_mkdir_lock(path, timeout=0, reclaim_dead=False).release()
        except ml.LockTimeoutError:
            successor_blocked = True
        if cm is not None:
            cm.__exit__(None, None, None)
        else:
            assert lease.release() is True
        results.append({
            "mode": mode,
            "collide": collide,
            "outcome": outcome,
            "still_held": still_held,
            "successor_blocked": successor_blocked,
        })
print(json.dumps(results), flush=True)
"""


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires os.fork")
def test_astra_fork_pid_collision_never_releases_parents_lock(tmp_path: Path) -> None:
    """
    Astra P1 (`fork` probe): a forked child whose numeric PID collides with its parent
    (e.g., PID 1 in a nested Linux PID namespace) never releases the parent's lock in
    direct, normal `with`, or exceptional `with` exit.
    """
    work = tmp_path / "fork_probe"
    work.mkdir()
    proc = subprocess.run(
        [sys.executable, "-c", _ASTRA_FORK_COLLISION_SCRIPT, str(work)],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=60.0,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    results = cast("list[dict[str, Any]]", json.loads(proc.stdout))
    assert len(results) == 6
    for row in results:
        assert row["still_held"] is True, row
        assert row["successor_blocked"] is True, row
        if row["mode"] == "direct":
            assert row["outcome"] == {"error": "RuntimeError"}, row
        else:
            assert "error" not in row["outcome"], row
    assert list(work.iterdir()) == []


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux nested PID namespaces")
def test_astra_fork_real_nested_pidns_pid1_collision(tmp_path: Path) -> None:
    """Real kernel PID-1 collision via nested `unshare --pid --fork` preserves parent's lock."""
    if shutil.which("unshare") is None:
        _skip_namespace_test("needs util-linux unshare")
    base_cmd = ["unshare", "--pid", "--fork"]
    if os.geteuid() != 0:
        base_cmd.insert(1, "--map-root-user")
    probe = subprocess.run([*base_cmd, "true"], capture_output=True, text=True, timeout=30.0)
    if probe.returncode != 0:
        _skip_namespace_test(f"nested PID namespaces not permitted: {probe.stderr.strip()}")
    script = (
        "import ctypes, os, sys\n"
        "from pathlib import Path\n"
        "import strif.mkdir_locking as ml\n"
        "CLONE_NEWPID = 0x20000000\n"
        "lock = Path(sys.argv[1])\n"
        "assert os.getpid() == 1\n"
        "lease = ml.acquire_mkdir_lock(lock, timeout=0, reclaim_dead=False)\n"
        "libc = ctypes.CDLL(None, use_errno=True)\n"
        "if libc.unshare(CLONE_NEWPID) != 0:\n"
        "    sys.exit(77)\n"
        "pid = os.fork()\n"
        "if pid == 0:\n"
        "    assert os.getpid() == 1\n"
        "    try:\n"
        "        lease.release()\n"
        "        os._exit(5)\n"
        "    except RuntimeError:\n"
        "        os._exit(0)\n"
        "_, st = os.waitpid(pid, 0)\n"
        "assert os.waitstatus_to_exitcode(st) == 0\n"
        "assert (lock / f'owner-{lease.token}.json').is_file()\n"
        "assert lease.release() is True\n"
    )
    lock_path = tmp_path / "nested_pid1.lock"
    proc = subprocess.run(
        [*base_cmd, sys.executable, "-c", script, str(lock_path)],
        env=_subproc_env(),
        capture_output=True,
        text=True,
        timeout=60.0,
    )
    if proc.returncode == 77:
        _skip_namespace_test("nested CLONE_NEWPID unshare not permitted")
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert list(tmp_path.iterdir()) == []


def test_astra_stale_name_delayed_operator_never_displaces_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Astra P2 (`stale_name` probe): a delayed operator holding a stale observation of dead
    token `T` cannot displace live successor `S`, even when `S` occupies the same lock path.
    """
    case_dir = tmp_path / "stale_name"
    case_dir.mkdir()
    lock_path = case_dir / "state.lock"
    token_t = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "import os, sys, strif; h = strif.acquire_mkdir_lock(sys.argv[1]); "
            "print(h.token, flush=True); os._exit(0)",
            str(lock_path),
        ],
        env=_subproc_env(),
        text=True,
        timeout=30.0,
    ).strip()
    assert _owner_file(lock_path, token_t).is_file()

    # Preserve a snapshot directory holding old owner-T.json to simulate stale cached lookups.
    stale_snapshot = case_dir / "stale_cache_snapshot"
    stale_snapshot.mkdir()
    old_owner_name = f"{LOCK_OWNER_FILE_PREFIX}{token_t}.json"
    old_owner_path = lock_path / old_owner_name
    stale_owner_path = stale_snapshot / old_owner_name
    stale_owner_path.write_bytes(_owner_file(lock_path, token_t).read_bytes())

    real_lstat = os.lstat
    real_listdir = os.listdir
    real_read = ml._read_regular_file
    real_rename = os.rename
    successors: list[MkdirLock] = []
    stale_reads: list[str] = []
    serve_stale = [False]
    interleaved = [False]

    def op_a_retires_and_s_acquires() -> None:
        out = subprocess.check_output(
            [
                sys.executable,
                "-c",
                "import sys, strif; print(strif.release_mkdir_lock(sys.argv[1], token=sys.argv[2]))",
                str(lock_path),
                token_t,
            ],
            env=_subproc_env(),
            text=True,
            timeout=30.0,
        ).strip()
        assert out == "True"
        assert not lock_path.exists()
        successors.append(acquire_mkdir_lock(lock_path, timeout=0.0, reclaim_dead=False))
        assert _owner_file(lock_path, successors[0].token).is_file()

    def stale_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> os.stat_result:
        if serve_stale[0] and dir_fd is None:
            p = Path(path)
            if p == lock_path:
                stale_reads.append("lstat")
                return real_lstat(stale_snapshot)
            if p == old_owner_path:
                stale_reads.append("lstat_owner")
                return real_lstat(stale_owner_path)
        if dir_fd is None:
            return real_lstat(path)
        return real_lstat(path, dir_fd=dir_fd)

    def stale_listdir(path: Any = ".") -> list[str]:
        if serve_stale[0] and not isinstance(path, int) and Path(path) == lock_path:
            stale_reads.append("listdir")
            return real_listdir(stale_snapshot)
        return real_listdir(path)

    def stale_read(
        path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
    ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
        if serve_stale[0] and path == old_owner_path:
            stale_reads.append("read")
            return real_read(stale_owner_path, max_bytes)
        return real_read(path, max_bytes)

    def delayed_b_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if not interleaved[0] and Path(dst).name.startswith("retire-"):
            interleaved[0] = True
            serve_stale[0] = False
            # Point B's retire rename at the REAL live lock directory occupied by S!
            return real_rename(lock_path / old_owner_name, dst)
        if src_dir_fd is None and dst_dir_fd is None:
            return real_rename(src, dst)
        return real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    op_a_retires_and_s_acquires()
    serve_stale[0] = True
    monkeypatch.setattr("os.lstat", stale_lstat)
    monkeypatch.setattr("os.listdir", stale_listdir)
    monkeypatch.setattr(ml, "_read_regular_file", stale_read)
    monkeypatch.setattr("os.rename", delayed_b_rename)
    try:
        assert release_mkdir_lock(lock_path, token=token_t) is False
    finally:
        monkeypatch.undo()

    assert interleaved == [True], "operator B rename did not fire"
    assert stale_reads, "operator B should have inspected stale lookups"
    assert _owner_file(lock_path, successors[0].token).is_file()
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0, reclaim_dead=False)
    assert exc_info.value.holder_token == successors[0].token
    assert successors[0].release() is True
    shutil.rmtree(stale_snapshot)
    assert list(case_dir.iterdir()) == []


def test_astra_windows_path_aliases_rejected_and_token_retirement_excludes_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Astra P3 (`alias` probe):
    1. Trailing `.`, trailing `' '`, and Windows DOS reserved names are rejected cross-platform.
    2. Even under a simulated filesystem alias mapping `q -> p`, token-named owner-file
       retirement never displaces successor `S`.
    """
    for bad in (
        "state.lock.",
        "state.lock ",
        "CON",
        "con.lock",
        "CON .lock",
        "PRN",
        "prn.txt",
        "AUX",
        "NUL",
        "nul.lock",
        "nul  .lock",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"com{i}.lock" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
        *(f"lpt{i}.lock" for i in range(1, 10)),
    ):
        with pytest.raises(ValueError, match="invalid lock path name"):
            acquire_mkdir_lock(tmp_path / bad, timeout=0.0)
        with pytest.raises(ValueError, match="invalid lock path name"):
            release_mkdir_lock(tmp_path / bad, token=ml._new_lock_token())

    # Simulate an OS alias mapping `q` (a valid distinct name) -> `p` on the fallback path.
    p = tmp_path / "state.lock"
    q = tmp_path / "STATE.LOCK"
    token_t = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "import os, sys, strif; h = strif.acquire_mkdir_lock(sys.argv[1]); "
            "print(h.token, flush=True); os._exit(0)",
            str(p),
        ],
        env=_subproc_env(),
        text=True,
        timeout=30.0,
    ).strip()

    real_rename = os.rename
    real_lstat = os.lstat
    real_stat = os.stat
    real_listdir = os.listdir
    real_utime = os.utime
    real_open = os.open
    real_io_open = io.open
    real_path_open = Path.open
    real_win_read = ml._win_read_regular_file
    live_successors: list[MkdirLock] = []
    intercepted = [False]

    def norm(x: Any) -> Any:
        if isinstance(x, (str, Path)):
            px = Path(x)
            if px == q:
                return p
            if px.parent == q:
                return p / px.name
        return x

    def move(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if not intercepted[0] and Path(src).parent == q and Path(dst).name.startswith("retire-"):
            intercepted[0] = True
            # Another operator retires T via canonical path p and successor S acquires p.
            assert release_mkdir_lock(p, token=token_t) is True
            live_successors.append(acquire_mkdir_lock(p, timeout=0.0, reclaim_dead=False))
        return real_rename(norm(src), norm(dst), *args, **kwargs)

    def _proxy(fn: Callable[..., Any]) -> Callable[..., Any]:
        def wrapped(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            return fn(norm(path), *args, **kwargs)

        return wrapped

    monkeypatch.setattr("os.lstat", _proxy(real_lstat))
    monkeypatch.setattr("os.stat", _proxy(real_stat))
    monkeypatch.setattr("os.listdir", _proxy(real_listdir))
    monkeypatch.setattr("os.utime", _proxy(real_utime))
    monkeypatch.setattr("os.open", _proxy(real_open))
    monkeypatch.setattr("io.open", _proxy(real_io_open))
    monkeypatch.setattr(Path, "open", _proxy(real_path_open))
    monkeypatch.setattr(ml, "_win_read_regular_file", _proxy(real_win_read))
    monkeypatch.setattr("os.rename", move)
    try:
        # Delayed release via alias `q` for old token T returns False and spares S!
        assert release_mkdir_lock(q, token=token_t) is False
    finally:
        monkeypatch.undo()

    assert intercepted == [True]
    assert len(live_successors) == 1
    assert _owner_file(p, live_successors[0].token).is_file()
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(p, timeout=0.0, reclaim_dead=False)
    assert live_successors[0].release() is True
    assert list(tmp_path.iterdir()) == []


def test_astra_handoff_all_four_cases_fixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Astra P4, P6, P8 (`handoff` probe): all 4 handoff defects are fixed:
    1. `flush_dir_open`: EIO on stage dir open under `fsync=True` propagates (never swallowed).
    2. `prune_interrupt_one_eio`: KeyboardInterrupt in post-commit prune + 1 transient EIO
       retries in outer rollback, leaving zero stranded lock.
    3. `interrupt_at_return`: KeyboardInterrupt right at `_finish_acquisition` return still
       triggers outer rollback (and attaches `__notes__` if rollback exhausts retries).
    4. `early_signal_release`: real SIGUSR1 handler releasing during `with` exit completes
       cleanly with no spurious `LockLostError`.
    """
    # 1. flush_dir_open (P6)
    if ml._O_DIRECTORY:
        lock1 = tmp_path / "flush_dir_open.lock"
        real_open = os.open
        fired = [False]

        def fail_stage_dir_open(
            path: os.PathLike[str] | str,
            flags: int,
            mode: int = 0o777,
            *,
            dir_fd: int | None = None,
        ) -> int:
            if (
                not fired[0]
                and isinstance(path, Path)
                and path.name.startswith("stage-")
                and flags & ml._O_DIRECTORY
            ):
                fired[0] = True
                raise OSError(errno.EIO, "simulated stage directory open EIO")
            return real_open(path, flags, mode, dir_fd=dir_fd)

        monkeypatch.setattr("os.open", fail_stage_dir_open)
        with pytest.raises(OSError) as exc_info:
            acquire_mkdir_lock(lock1, timeout=0.0, fsync=True)
        monkeypatch.setattr("os.open", real_open)
        assert exc_info.value.errno == errno.EIO
        assert fired == [True]
        assert not lock1.exists()

    # 2. prune_interrupt_one_eio (P4)
    lock2 = tmp_path / "prune_interrupt_one_eio.lock"
    real_release = ml._release_checked
    release_calls = [0]

    def fail_once_then_succeed(*args: Any, **kwargs: Any) -> bool:
        release_calls[0] += 1
        if release_calls[0] == 1:
            raise OSError(errno.EIO, "transient release failure")
        return cast(bool, real_release(*args, **kwargs))

    def interrupt_prune(*_args: Any, **_kwargs: Any) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(ml, "_prune_expired_sidecars", interrupt_prune)
    monkeypatch.setattr(ml, "_release_checked", fail_once_then_succeed)
    monkeypatch.setattr(ml, "_RECONCILE_POLL_S", 0.0)
    with pytest.raises(KeyboardInterrupt):
        acquire_mkdir_lock(lock2, timeout=0.5)
    monkeypatch.undo()
    assert release_calls == [2]
    assert not lock2.exists()

    # 3a. interrupt_at_return (P4): outer rollback releases cleanly when return is interrupted.
    lock3 = tmp_path / "interrupt_at_return.lock"
    traced = [False]

    def interrupt_on_return(frame: FrameType, event: str, _arg: object) -> Any:
        if frame.f_code.co_name == "_finish_acquisition" and event == "return" and not traced[0]:
            traced[0] = True
            raise KeyboardInterrupt
        return interrupt_on_return

    sys.settrace(interrupt_on_return)
    try:
        with pytest.raises(KeyboardInterrupt):
            acquire_mkdir_lock(lock3, timeout=0.0)
    finally:
        sys.settrace(None)
    assert traced == [True]
    assert not lock3.exists()

    # 3b. interrupt_at_return + persistent rollback failure -> attaches token note!
    lock3b = tmp_path / "interrupt_at_return_note.lock"
    traced[0] = False

    def always_fail_release(*_args: Any, **_kwargs: Any) -> bool:
        raise OSError(errno.EIO, "persistent rollback failure")

    monkeypatch.setattr(ml, "_release_checked", always_fail_release)
    monkeypatch.setattr(ml, "_RECONCILE_POLL_S", 0.0)
    sys.settrace(interrupt_on_return)
    try:
        with pytest.raises(KeyboardInterrupt) as ki_info:
            acquire_mkdir_lock(lock3b, timeout=0.0)
    finally:
        sys.settrace(None)
        monkeypatch.undo()
    assert traced == [True]
    tok3b = json.loads(_only_owner_file(lock3b).read_text(encoding="utf-8"))["token"]
    notes = getattr(ki_info.value, "__notes__", [])
    assert any(tok3b in note and "release_mkdir_lock(" in note for note in notes)
    assert release_mkdir_lock(lock3b, token=tok3b) is True

    # 4. early_signal_release (P8): SIGUSR1 during `with` exit does NOT raise LockLostError!
    if sys.platform != "win32":
        lock4 = tmp_path / "early_signal_release.lock"
        script = (
            "import os, signal, sys\n"
            "import strif.mkdir_locking as ml\n"
            "from strif import mkdir_lock\n"
            "events = []\n"
            "real_touch = ml._touch_owner_file_best_effort\n"
            "fired = []\n"
            "def send_sig(*args, **kwargs):\n"
            "    if not fired:\n"
            "        fired.append(True)\n"
            "        events.append('sigusr1')\n"
            "        os.kill(os.getpid(), signal.SIGUSR1)\n"
            "    return real_touch(*args, **kwargs)\n"
            "ml._touch_owner_file_best_effort = send_sig\n"
            "with mkdir_lock(sys.argv[1], timeout=0) as lease:\n"
            "    signal.signal(signal.SIGUSR1, lambda *_: events.append(lease.release()))\n"
            "print('ok', events, lease.released, flush=True)\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script, str(lock4)],
            env=_subproc_env(),
            capture_output=True,
            text=True,
            timeout=60.0,
        )
        assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
        assert proc.stdout.strip() == "ok ['sigusr1', True] True"
    assert list(tmp_path.iterdir()) == []


def test_astra_two_operators_strictly_at_most_one_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Astra P7 (`two_operators` probe): two concurrent operators racing to release the same
    token result in strictly one returning `True` and the other returning `False`.
    """
    lock_path = tmp_path / "shared.lock"
    token = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "import os, sys, strif; h = strif.acquire_mkdir_lock(sys.argv[1]); "
            "print(h.token, flush=True); os._exit(0)",
            str(lock_path),
        ],
        env=_subproc_env(),
        text=True,
        timeout=30.0,
    ).strip()

    real_rename = os.rename
    other_result: list[str] = []
    paused_hit_enoent = [False]

    def pause_before_retire(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if not other_result and Path(dst).name.startswith("retire-"):
            ret = subprocess.check_output(
                [
                    sys.executable,
                    "-c",
                    "import sys, strif; print(strif.release_mkdir_lock(sys.argv[1], token=sys.argv[2]))",
                    str(lock_path),
                    token,
                ],
                env=_subproc_env(),
                text=True,
                timeout=30.0,
            ).strip()
            other_result.append(ret)
            try:
                real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            except FileNotFoundError:
                paused_hit_enoent[0] = True
                raise
            return
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", pause_before_retire)
    paused_result = release_mkdir_lock(lock_path, token=token)
    monkeypatch.undo()

    assert other_result == ["True"]
    assert paused_hit_enoent == [True]
    assert paused_result is False
    assert list(tmp_path.iterdir()) == []


def test_guard_2_detach_first_clean_dir_on_expired_stage_pruning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Guard #2: third-party pruning of an expired `stage-<token>/` renames it to `clean-<id>/`
    BEFORE unlinking `owner-<token>.json`, so a paused acquirer can never commit an empty stage.
    """
    lock_path = tmp_path / "detach.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    tok = ml._new_lock_token()
    stage_dir = locktmp / f"stage-{tok}"
    _write_owner_record(stage_dir, _dead_owner_record(tok, lock_name=lock_path.name))
    old = time.time() - 10_000
    os.utime(_owner_file(stage_dir, tok), (old, old))
    os.utime(stage_dir, (old, old))

    events: list[str] = []
    real_rename = os.rename
    real_unlink = os.unlink

    def spy_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(src).name == f"stage-{tok}" and Path(dst).name.startswith("clean-"):
            events.append("detach-to-clean")
        real_rename(src, dst, *args, **kwargs)

    def spy_unlink(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path).name == f"{LOCK_OWNER_FILE_PREFIX}{tok}.json":
            events.append("unlink-owner")
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr("os.rename", spy_rename)
    monkeypatch.setattr("os.unlink", spy_unlink)
    assert ml._prune_expired_sidecars(lock_path, 60.0) is True
    monkeypatch.undo()
    assert events == ["detach-to-clean", "unlink-owner"]
    assert list(tmp_path.iterdir()) == []


def test_guard_3_owner_file_mode_0664_and_retire_receipt_max_mtime_ctime_aging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Guard #3: `owner-<token>.json` is created mode `0o664` (umask-masked), touched best-effort
    before retire rename, and `retire-*.json` pruning uses `max(st_mtime, st_ctime)` on POSIX
    so a long-held lock's backdated mtime is not prematurely pruned during lost-reply recovery.
    """
    lock_path = tmp_path / "fresh.lock"
    if sys.platform != "win32":
        old_umask = os.umask(0o002)
        try:
            lease = acquire_mkdir_lock(lock_path)
            mode = stat.S_IMODE(os.lstat(_owner_file(lock_path, lease.token)).st_mode)
            assert mode == 0o664
        finally:
            os.umask(old_umask)
        touched = [0]
        real_touch = ml._touch_owner_file_best_effort

        def spy_touch(path: Path, owner_name: str) -> None:
            touched[0] += 1
            real_touch(path, owner_name)

        monkeypatch.setattr(ml, "_touch_owner_file_best_effort", spy_touch)
        assert lease.release() is True
        monkeypatch.undo()
        assert touched == [1]

    # Backdated mtime + fresh ctime on POSIX -> NOT pruned while ctime is fresh!
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    tok = ml._new_lock_token()
    retire_file = locktmp / f"retire-{ml._new_lock_token()}.json"
    retire_file.write_text(
        json.dumps(_dead_owner_record(tok, lock_name=lock_path.name)), encoding="utf-8"
    )
    ancient = time.time() - 86_400.0
    os.utime(retire_file, (ancient, ancient))
    st = os.lstat(retire_file)
    now = time.time()
    if sys.platform != "win32":
        assert ml._retire_receipt_age_s(st, now) < 60.0
        assert ml._prune_expired_sidecars(lock_path, 300.0, now_s=now) is False
        assert retire_file.is_file()
        # Once `now_s` exceeds `max(st_mtime, st_ctime) + retention_s`, it IS pruned!
        future = max(st.st_mtime, st.st_ctime) + 301.0
        assert ml._prune_expired_sidecars(lock_path, 300.0, now_s=future) is True
        assert not retire_file.exists()
    else:
        assert ml._retire_receipt_age_s(st, now) > 80_000.0
        assert ml._prune_expired_sidecars(lock_path, 300.0, now_s=now) is True
        assert not retire_file.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("retire_errno", [errno.ENOENT, errno.ESTALE, errno.EINVAL])
def test_guard_4_lost_nfs_rename_reply_on_commit_empty_same_inode_and_retire_errnos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retire_errno: int
) -> None:
    """
    Guard #4:
    - Commit lost-reply when same-inode `<lock>` is already empty (operator retired it)
      returns `None` so acquisition restages cleanly.
    - Retire lost-reply raising ENOENT / ESTALE / macOS EINVAL verifies `retire-<id>.json`
      and completes cleanup cleanly, returning `True`.
    """
    # Part 1: Commit lost-reply + operator retires before reconcile -> empty same-inode -> restages!
    if retire_errno == errno.ENOENT:
        lock_a = tmp_path / "commit_retired.lock"
        real_rename = os.rename
        dropped = [False]

        def commit_then_retire_and_drop(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
            real_rename(src, dst, *args, **kwargs)
            if Path(dst) == lock_a and not dropped[0]:
                dropped[0] = True
                # Simulate operator removing owner file while leaving same-inode <lock> empty.
                _only_owner_file(lock_a).unlink()
                raise FileNotFoundError(errno.ENOENT, "simulated lost NFSv3 RENAME reply")

        monkeypatch.setattr("os.rename", commit_then_retire_and_drop)
        lease_a = acquire_mkdir_lock(lock_a, timeout=5.0)
        monkeypatch.setattr("os.rename", real_rename)
        assert dropped == [True]
        assert _owner_file(lock_a, lease_a.token).is_file()
        assert lease_a.release() is True

    # Part 2: Retire lost-reply across ENOENT, ESTALE, and macOS EINVAL.
    lock_b = tmp_path / f"retire_lost_{retire_errno}.lock"
    lease_b = acquire_mkdir_lock(lock_b)
    real_rename = os.rename
    dropped_retire = [False]

    def retire_then_drop(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        real_rename(src, dst, *args, **kwargs)
        if Path(dst).name.startswith("retire-") and not dropped_retire[0]:
            dropped_retire[0] = True
            raise OSError(retire_errno, f"simulated lost retire reply ({retire_errno})")

    monkeypatch.setattr("os.rename", retire_then_drop)
    assert lease_b.release() is True
    monkeypatch.setattr("os.rename", real_rename)
    assert dropped_retire == [True]
    assert not lock_b.exists()
    assert not _locktmp(lock_b).exists()


def test_guard_5_platform_agnostic_empty_lock_recovery_and_windows_delete_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Guard #5 + Audit A:
    - Platform-agnostic empty `<lock>/` recovery via `os.rmdir` works when `os.rename` refuses
      empty destinations (NTFS/SMB), even with `timeout=0.0`.
    - An unremovable empty `<lock>/` reports `holder_state == "contended"`.
    - Windows `PermissionError` (`STATUS_DELETE_PENDING`) retries boundedly during inspection
      and direct Windows `os.rename` inspects immediately on `PermissionError`.
    """
    # 1. Empty <lock> + os.rename refusing empty dir -> rmdir + retry succeeds at timeout=0!
    lock_a = tmp_path / "smb_empty.lock"
    lock_a.mkdir()
    real_rename = os.rename
    refused_empty = [0]

    def refuse_rename_onto_empty(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_a and lock_a.is_dir() and not list(lock_a.iterdir()):
            refused_empty[0] += 1
            raise FileExistsError(errno.EEXIST, "SMB/NTFS refuses rename over empty dir")
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", refuse_rename_onto_empty)
    lease = acquire_mkdir_lock(lock_a, timeout=0.0)
    monkeypatch.setattr("os.rename", real_rename)
    assert refused_empty == [1]
    assert lease.release() is True

    # 2. Persistent unremovable empty <lock> -> LockTimeoutError with holder_state="contended".
    lock_b = tmp_path / "stuck_empty.lock"
    lock_b.mkdir()

    def block_rmdir(*_args: Any, **_kwargs: Any) -> bool:
        return False

    def refuse_lock_b(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_b:
            raise FileExistsError(errno.EEXIST, "refused")
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(ml, "_try_rmdir_empty_lock", block_rmdir)
    monkeypatch.setattr("os.rename", refuse_lock_b)
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_b, timeout=0.0)
    monkeypatch.undo()
    assert exc_info.value.holder_state == "contended"
    lock_b.rmdir()

    # 3. Windows STATUS_DELETE_PENDING bounded retry in _inspect_lock_path_win & direct rename.
    lock_c = tmp_path / "win_dp.lock"
    lock_c.mkdir()
    real_lstat = os.lstat
    dp_hits = [0]

    def delete_pending_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == lock_c and dp_hits[0] < 2:
            dp_hits[0] += 1
            raise PermissionError(errno.EACCES, "STATUS_DELETE_PENDING")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ml, "_WIN_RETRY_POLL_S", 0.0)
    monkeypatch.setattr("os.lstat", delete_pending_lstat)
    insp = ml._inspect_lock_path(lock_c)
    assert dp_hits == [2]
    assert insp.kind == "empty"
    monkeypatch.setattr("os.lstat", real_lstat)

    # Direct Windows os.rename PermissionError onto a regular file raises NotADirectoryError at once.
    reg_file = tmp_path / "win_reg.lock"
    reg_file.write_text("file", encoding="utf-8")

    def win_perm_on_file(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == reg_file:
            raise PermissionError(errno.EACCES, "Win32 ERROR_ACCESS_DENIED")
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", win_perm_on_file)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(reg_file, timeout=5.0)
    monkeypatch.undo()
    reg_file.unlink()
    lock_c.rmdir()
    assert list(tmp_path.iterdir()) == []


def test_guard_6_in_flight_inspection_transition_and_mismatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Guard #6:
    - If `owner-<tok>.json` vanishes between `listdir` and `open` while `<lock>` is live,
      inspection re-lists to `"empty"` (or `"absent"`), NEVER `"unexpected"`.
    - Stale READDIR cache still listing the vanished entry triggers safe `os.rmdir(<lock>)`.
    - Filename-token mismatch, `lock_name` mismatch, and multi-entry dirs are `"unexpected"`.
    """
    # 1. In-flight transition: owner file retired right between listdir and open -> "empty".
    lock_a = tmp_path / "inflight.lock"
    lease_a = acquire_mkdir_lock(lock_a)
    owner_name_a = f"{LOCK_OWNER_FILE_PREFIX}{lease_a.token}.json"
    real_open = os.open
    removed = [False]

    def retire_between_listdir_and_open(
        path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> int:
        if not removed[0] and Path(path) == lock_a / owner_name_a:
            removed[0] = True
            _owner_file(lock_a, lease_a.token).unlink()
        return real_open(path, flags, mode, dir_fd=dir_fd)

    if sys.platform != "win32":
        monkeypatch.setattr("os.open", retire_between_listdir_and_open)
        insp_a = ml._inspect_lock_path(lock_a)
        monkeypatch.setattr("os.open", real_open)
        assert removed == [True]
        assert insp_a.kind == "empty"
    else:
        _owner_file(lock_a, lease_a.token).unlink()
        assert ml._inspect_lock_path(lock_a).kind == "empty"
    lock_a.rmdir()

    # 2. Stale READDIR cache always returns gone entry while dir is actually empty -> rmdir -> "absent".
    lock_b = tmp_path / "stale_readdir.lock"
    lock_b.mkdir()
    ghost = f"{LOCK_OWNER_FILE_PREFIX}{ml._new_lock_token()}.json"
    real_listdir = os.listdir

    def ghost_listdir(*_args: Any, **_kwargs: Any) -> list[str]:
        return [ghost]

    monkeypatch.setattr("os.listdir", ghost_listdir)
    insp_b = ml._inspect_lock_path(lock_b)
    monkeypatch.setattr("os.listdir", real_listdir)
    assert insp_b.kind == "absent"
    assert not lock_b.exists()

    # 3. Filename-token mismatch -> "unexpected".
    lock_c = tmp_path / "tok_mismatch.lock"
    tok_file = ml._new_lock_token()
    tok_body = ml._new_lock_token()
    _write_owner_record(
        lock_c,
        _dead_owner_record(tok_body, lock_name=lock_c.name),
        filename=f"{LOCK_OWNER_FILE_PREFIX}{tok_file}.json",
    )
    insp_c = ml._inspect_lock_path(lock_c)
    assert insp_c.kind == "unexpected" and "token mismatch" in insp_c.detail
    shutil.rmtree(lock_c)

    # 4. Differing `lock_name` is informational on read (Review Q11) -> still "valid"!
    lock_d = tmp_path / "name_mismatch.lock"
    _write_owner_record(lock_d, _dead_owner_record(lock_name="other.lock"))
    insp_d = ml._inspect_lock_path(lock_d)
    assert insp_d.kind == "valid"
    shutil.rmtree(lock_d)

    # 5. Two entries in lock directory -> "unexpected".
    lock_e = tmp_path / "two_entries.lock"
    _write_owner_record(lock_e, _dead_owner_record(lock_name=lock_e.name))
    (lock_e / "extra.txt").write_text("junk", encoding="utf-8")
    insp_e = ml._inspect_lock_path(lock_e)
    assert insp_e.kind == "unexpected" and "2 entries" in insp_e.detail
    shutil.rmtree(lock_e)
    assert list(tmp_path.iterdir()) == []


def test_guard_7_release_on_same_inode_empty_lock_returns_false_not_oserror(
    tmp_path: Path,
) -> None:
    """
    Guard #7: `MkdirLock.release()` on a same-inode empty `<lock>/` returns `False` (and
    `mkdir_lock()` raises `LockLostError`), NOT `OSError`; corrupt `owner-<token>.json`
    at the same inode still raises `OSError`.
    """
    # 1. Split release on same-inode empty <lock> -> False.
    lock_a = tmp_path / "same_ino_empty.lock"
    lease_a = acquire_mkdir_lock(lock_a)
    ino_before = os.lstat(lock_a).st_ino
    _owner_file(lock_a, lease_a.token).unlink()
    assert os.lstat(lock_a).st_ino == ino_before
    assert lease_a.release() is False
    lock_a.rmdir()

    # 2. Context manager exit on same-inode empty <lock> -> LockLostError (not OSError).
    lock_b = tmp_path / "same_ino_ctx.lock"
    with pytest.raises(LockLostError):
        with mkdir_lock(lock_b) as lease_b:
            _owner_file(lock_b, lease_b.token).unlink()
    lock_b.rmdir()

    # 3. Corrupt owner-<token>.json at the same inode -> OSError (fail closed).
    lock_c = tmp_path / "same_ino_corrupt.lock"
    lease_c = acquire_mkdir_lock(lock_c)
    _owner_file(lock_c, lease_c.token).write_text("{corrupt", encoding="utf-8")
    with pytest.raises(OSError, match="refusing to release lock path"):
        lease_c.release()
    shutil.rmtree(lock_c)
    assert list(tmp_path.iterdir()) == []


def test_guard_8_release_ordering_no_open_dir_fds_and_nfs_silly_rename_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Guard #8: Unified path-based release keeps zero open directory fds across `os.rmdir(<lock>)`
    and `os.rmdir(.locktmp)`, orders `rmdir(<lock>)` -> `unlink(retire-...)` -> `rmdir(.locktmp)`,
    and never touches NFS `.nfs*` silly-rename files inside `.locktmp/`.
    """
    lock_path = tmp_path / "fd_order.lock"
    locktmp = _locktmp(lock_path)
    lease = acquire_mkdir_lock(lock_path)

    events: list[str] = []
    tracked_dir_fds: set[int] = set()
    real_open = os.open
    real_close = os.close
    real_rmdir = os.rmdir
    real_unlink = os.unlink

    def spy_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        fd = real_open(path, flags, mode, dir_fd=dir_fd)
        if Path(path) in {lock_path, locktmp}:
            tracked_dir_fds.add(fd)
        return fd

    def spy_close(fd: int) -> None:
        tracked_dir_fds.discard(fd)
        real_close(fd)

    def spy_rmdir(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == lock_path:
            assert not tracked_dir_fds, "no directory fd may be open during rmdir(<lock>)"
            events.append("rmdir-lock")
        elif Path(path) == locktmp:
            assert not tracked_dir_fds, "no directory fd may be open during rmdir(.locktmp)"
            events.append("rmdir-locktmp")
        real_rmdir(path, *args, **kwargs)

    def spy_unlink(path: Any, *args: Any, dir_fd: int | None = None, **kwargs: Any) -> None:
        if Path(path).name.startswith("retire-"):
            events.append("unlink-retire")
        real_unlink(path, *args, dir_fd=dir_fd, **kwargs)

    monkeypatch.setattr("os.open", spy_open)
    monkeypatch.setattr("os.close", spy_close)
    monkeypatch.setattr("os.rmdir", spy_rmdir)
    monkeypatch.setattr("os.unlink", spy_unlink)
    assert lease.release() is True
    monkeypatch.undo()

    assert events.index("rmdir-lock") < events.index("unlink-retire")
    assert events.index("unlink-retire") < events.index("rmdir-locktmp")

    # NFS silly-rename file inside .locktmp/ is ignored even when aged.
    locktmp.mkdir()
    nfs_file = locktmp / ".nfs000000000123456700000001"
    nfs_file.write_bytes(b"nfs-open-unlinked")
    old = time.time() - 10_000
    os.utime(nfs_file, (old, old))
    assert ml._prune_expired_sidecars(lock_path, 60.0) is False
    assert nfs_file.is_file()
    nfs_file.unlink()
    locktmp.rmdir()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sticky bit semantics")
def test_guard_9_sticky_parent_cross_user_reclaim_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Guard #9: when `lock_path.parent` has the sticky bit (`S_ISVTX`, e.g. `/tmp`) and the
    dead lock belongs to another UID (and caller is non-root), `_reclaim_dead_lock` returns
    `"denied"` immediately without touching `owner-<token>.json`.
    """
    sticky_dir = tmp_path / "sticky"
    sticky_dir.mkdir()
    sticky_dir.chmod(0o1777)
    if not (os.stat(sticky_dir).st_mode & stat.S_ISVTX):
        pytest.skip("filesystem does not honor S_ISVTX")

    lock_path = sticky_dir / "other.lock"
    tok = ml._new_lock_token()
    _write_owner_record(lock_path, _dead_owner_record(tok, lock_name=lock_path.name))
    insp = ml._inspect_lock_path(lock_path)
    rename_called = [False]
    real_rename = os.rename

    def forbid_rename(*args: Any, **kwargs: Any) -> None:
        rename_called[0] = True
        real_rename(*args, **kwargs)

    monkeypatch.setattr("os.rename", forbid_rename)
    assert ml._reclaim_dead_lock(lock_path, insp, own_uid=insp.uid + 1) == "denied"
    assert rename_called == [False]
    assert _owner_file(lock_path, tok).is_file()

    # Same UID (or root UID 0) is NOT blocked by the sticky guard.
    monkeypatch.setattr("os.rename", real_rename)
    assert ml._reclaim_dead_lock(lock_path, insp, own_uid=0) == "reclaimed"
    assert not lock_path.exists()
    sticky_dir.chmod(0o755)
    sticky_dir.rmdir()
    assert list(tmp_path.iterdir()) == []


def test_audit_a_timeout_zero_no_disk_probe_acl_xattrs_and_macos_gethostuuid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Audit A fixes:
    - `timeout=0.0` against a contended lock performs zero `_probe_fs_now` disk probes.
    - `_locktmp_shuts_out_holder()` checks POSIX/NFSv4 ACL xattrs via `os.listxattr`.
    - macOS `libc.gethostuuid` has explicit `argtypes` and `restype`.
    """
    # 1. Zero disk probes on timeout=0.0
    lock_path = tmp_path / "no_probe.lock"
    holder = acquire_mkdir_lock(lock_path)
    probe_calls = [0]

    def fail_probe(*_args: Any, **_kwargs: Any) -> float:
        probe_calls[0] += 1
        raise AssertionError("_probe_fs_now must not be called on timeout")

    monkeypatch.setattr(ml, "_probe_fs_now", fail_probe)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    monkeypatch.undo()
    assert probe_calls == [0]
    assert holder.release() is True

    # 2. POSIX/NFSv4 ACL xattr detection in _locktmp_shuts_out_holder
    if sys.platform != "win32":
        acl_lock = tmp_path / "acl.lock"
        acl_lt = _locktmp(acl_lock)
        acl_lt.mkdir()
        os.chmod(acl_lt, 0o755)
        own_uid = os.lstat(acl_lt).st_uid
        other_user = ml._LockInspection(kind="valid", uid=own_uid + 1)

        def empty_listxattr(*_args: Any, **_kwargs: Any) -> list[str]:
            return []

        monkeypatch.setattr(os, "listxattr", empty_listxattr, raising=False)
        assert ml._locktmp_shuts_out_holder(acl_lock, other_user) is True

        for acl_xattr in (
            "system.posix_acl_access",
            "system.posix_acl_default",
            "system.nfs4_acl",
        ):
            seen_kwargs: list[dict[str, Any]] = []

            def fake_listxattr(
                _p: Any,
                *,
                _attr: str = acl_xattr,
                _seen: list[dict[str, Any]] = seen_kwargs,
                **kw: Any,
            ) -> list[str]:
                _seen.append(kw)
                return [_attr]

            monkeypatch.setattr(os, "listxattr", fake_listxattr, raising=False)
            assert ml._locktmp_shuts_out_holder(acl_lock, other_user) is False
            assert seen_kwargs == [{"follow_symlinks": False}]
        monkeypatch.undo()
        acl_lt.rmdir()

    # 3. macOS libc.gethostuuid explicit argtypes/restype
    if sys.platform == "darwin":
        libc = ml._macos_libc()
        assert libc is not None
        assert len(libc.gethostuuid.argtypes) == 2
        assert libc.gethostuuid.restype is ctypes.c_int

    assert list(tmp_path.iterdir()) == []


def test_wire_schema_v1_optional_nullable_owner_keys_and_v1x_unknown_keys(
    tmp_path: Path,
) -> None:
    """
    Spec v1.0 schema flexibility (`strif-llg2`):
    - Omitted nullable `owner` keys default to `None` on read; `host` and `pid` are required.
    - Unknown extra keys at top level and inside `owner` are ignored for `mkdir_lock/v1.x`.
    - Invalid types on present optional keys and `v2.0` major versions still fail closed.
    """
    # 1. Minimal v1.0 record with all 6 nullable owner keys omitted.
    lock_min = tmp_path / "minimal.lock"
    tok_min = ml._new_lock_token()
    _write_owner_record(
        lock_min,
        {
            "format": "mkdir_lock/v1.0",
            "lock_name": lock_min.name,
            "token": tok_min,
            "owner": {"host": "remote.example", "pid": 4242},
        },
    )
    insp_min = ml._inspect_lock_path(lock_min)
    assert insp_min.kind == "valid"
    assert insp_min.token == tok_min
    assert insp_min.owner is not None
    for nullable_key in (
        "machine_id",
        "boot_id",
        "pidns",
        "timens",
        "start_ticks",
        "create_time",
    ):
        assert nullable_key in insp_min.owner and insp_min.owner[nullable_key] is None
    assert release_mkdir_lock(lock_min, token=tok_min) is True

    # 2. Forward-compatible mkdir_lock/v1.1 record with unknown extra keys at top level & owner.
    lock_v11 = tmp_path / "future_v11.lock"
    tok_v11 = ml._new_lock_token()
    _write_owner_record(
        lock_v11,
        {
            "format": "mkdir_lock/v1.1",
            "lock_name": lock_v11.name,
            "token": tok_v11,
            "acquired_at": "2026-12-20T00:00:00Z",
            "future_meta": {"tier": 2},
            "owner": {
                **_dead_owner_identity(),
                "container_name": "worker-1",
                "future_flag": True,
            },
        },
    )
    insp_v11 = ml._inspect_lock_path(lock_v11)
    assert insp_v11.kind == "valid"
    assert insp_v11.token == tok_v11
    # Proven-dead v1.1 record is still cleanly reclaimed!
    lease_v11 = acquire_mkdir_lock(lock_v11, timeout=0.0)
    assert lease_v11.release() is True

    # 3. Unknown v2.0 major version fails closed.
    lock_v2 = tmp_path / "future_v20.lock"
    _write_owner_record(
        lock_v2,
        {
            "format": "mkdir_lock/v2.0",
            "lock_name": lock_v2.name,
            "token": ml._new_lock_token(),
            "owner": {"host": "remote.example", "pid": 4242},
        },
    )
    insp_v2 = ml._inspect_lock_path(lock_v2)
    assert insp_v2.kind == "unexpected" and "unsupported lock format" in insp_v2.detail
    shutil.rmtree(lock_v2)

    # 4. Present optional keys with invalid types fail closed.
    for bad_owner in (
        {"host": "remote.example", "pid": 4242, "start_ticks": -1},
        {"host": "remote.example", "pid": 4242, "machine_id": 123},
        {"host": "remote.example", "pid": 4242, "create_time": "not-a-float"},
        {"host": "", "pid": 4242},
        {"host": "remote.example"},
        {"pid": 4242},
    ):
        assert ml._validate_owner(bad_owner) is None, bad_owner

    assert list(tmp_path.iterdir()) == []


#
# ---- Stack #23 Review Findings Regressions (H1, H2, M1, M2, L1) ----


def test_early_release_after_external_lock_loss_still_reports_lock_lost_on_exit(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    H1: if a lock is lost externally inside `with mkdir_lock()` and `lease.release()` runs
    early (or from a signal handler) returning `False`, normal `with` exit still raises
    `LockLostError`, and exceptional exit logs the lost-lock warning while propagating the
    body exception.
    """
    lock_path = tmp_path / "early_lost.lock"

    # 1. Normal exit after external loss + early release() returning False -> LockLostError.
    with pytest.raises(LockLostError) as exc_info:
        with mkdir_lock(lock_path) as lease:
            assert release_mkdir_lock(lock_path, token=lease.token) is True
            assert lease.release() is False
            assert lease.released is False
            # Subsequent duplicate release() also returns False and keeps released == False.
            assert lease.release() is False
            assert lease.released is False
    assert exc_info.value.lock_path == lock_path
    assert list(tmp_path.iterdir()) == []

    # 2. Exceptional exit after external loss + early release() returning False -> logs warning
    #    and propagates body exception.
    caplog.clear()
    with (
        caplog.at_level(logging.WARNING, logger="strif.mkdir_locking"),
        pytest.raises(RuntimeError, match="body boom"),
        mkdir_lock(lock_path) as lease,
    ):
        assert release_mkdir_lock(lock_path, token=lease.token) is True
        assert lease.release() is False
        assert lease.released is False
        raise RuntimeError("body boom")
    assert any("no longer held by this acquisition" in r.getMessage() for r in caplog.records)
    assert list(tmp_path.iterdir()) == []


def test_retire_lock_caps_retry_window_at_win_retry_s_and_yields_to_poll_interval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    H2: `_retire_lock()` caps its retry deadline at `_WIN_RETRY_S` so persistent
    `PermissionError` during dead-owner reclaim yields back to the contention loop's
    `poll_interval` instead of busy-spinning at 100 Hz for the entire `timeout`.
    """
    lock_path = tmp_path / "capped_retire.lock"
    dead_token = ml._new_lock_token()
    _write_owner_record(lock_path, _dead_owner_record(dead_token, lock_name=lock_path.name))

    now = [1000.0]
    sleeps: list[float] = []
    retire_renames = [0]
    real_rename = os.rename

    def fake_monotonic() -> float:
        return now[0]

    def fake_sleep(dt: float) -> None:
        sleeps.append(dt)
        now[0] += max(0.0, dt)

    def deny_retire_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst).name.startswith("retire-"):
            retire_renames[0] += 1
            raise PermissionError(errno.EACCES, "simulated persistent retire denial", str(src))
        if src_dir_fd is None and dst_dir_fd is None:
            return real_rename(src, dst)
        return real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def fixed_jitter() -> float:
        return 1.0

    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    monkeypatch.setattr(ml, "_poll_jitter", fixed_jitter)
    monkeypatch.setattr("os.rename", deny_retire_rename)

    # 1. Direct `_retire_lock()` call with a far-future retry_deadline stops at _WIN_RETRY_S.
    t0 = now[0]
    with pytest.raises(PermissionError, match="simulated persistent retire denial"):
        ml._retire_lock(lock_path, token=dead_token, retry_deadline=t0 + 20.0)
    elapsed_direct = now[0] - t0
    assert elapsed_direct == pytest.approx(ml._WIN_RETRY_S, abs=ml._WIN_RETRY_POLL_S + 1e-6)
    assert retire_renames[0] <= int(ml._WIN_RETRY_S / ml._WIN_RETRY_POLL_S) + 5

    # 2. Contention loop with timeout > _WIN_RETRY_S and poll_interval > _WIN_RETRY_S yields
    #    back to `poll_interval` instead of busy-spinning for the full timeout.
    sleeps.clear()
    retire_renames[0] = 0
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=5.0, poll_interval=2.0, reclaim_dead=True)
    # Outer loop must have slept for the 2.0s poll_interval (not 0.01s for 5.0s = 500 attempts).
    assert any(dt >= 1.5 for dt in sleeps), f"expected outer poll_interval sleep, got {sleeps[:10]}"
    assert retire_renames[0] < 300, f"expected bounded retire attempts, got {retire_renames[0]}"

    monkeypatch.undo()
    assert release_mkdir_lock(lock_path, token=dead_token) is True
    assert list(tmp_path.iterdir()) == []


def test_release_retries_estale_on_locktmp_lstat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1: transient `ESTALE` on `os.lstat(locktmp)` inside `_ensure_locktmp_dir()` is retried."""
    lock_path = tmp_path / "race.lock"
    locktmp = _locktmp(lock_path)
    lease = acquire_mkdir_lock(lock_path)
    locktmp.mkdir(exist_ok=True)

    real_lstat = os.lstat
    estale_left = [2]

    def flaky_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> os.stat_result:
        if dir_fd is None and Path(path) == locktmp and estale_left[0] > 0:
            estale_left[0] -= 1
            raise OSError(errno.ESTALE, "Stale file handle", str(path))
        if dir_fd is None:
            return real_lstat(path)
        return real_lstat(path, dir_fd=dir_fd)

    monkeypatch.setattr("os.lstat", flaky_lstat)
    try:
        assert lease.release() is True
    finally:
        monkeypatch.undo()
    assert estale_left == [0]
    assert list(tmp_path.iterdir()) == []


def test_inspect_recovers_from_stale_readdir_estale_and_raises_on_live_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    M2.1 & M2.2: `_inspect_lock_path()` recovers from stale NFS READDIR `ESTALE` on an
    actually-empty directory even when `raise_on_error=True`, while still raising `ESTALE`
    on a live unreadable record.
    """
    lock_path = tmp_path / "stale_readdir.lock"
    lock_path.mkdir()
    ghost_owner = f"{LOCK_OWNER_FILE_PREFIX}{ml._new_lock_token()}.json"

    real_read = ml._read_regular_file
    real_listdir = os.listdir

    def stale_read(
        path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
    ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
        if path == lock_path / ghost_owner:
            raise OSError(errno.ESTALE, "Stale file handle", str(path))
        return real_read(path, max_bytes)

    def stale_listdir(path: Any = ".") -> list[str]:
        if not isinstance(path, int) and Path(path) == lock_path:
            return [ghost_owner]
        return real_listdir(path)

    monkeypatch.setattr(ml, "_read_regular_file", stale_read)
    monkeypatch.setattr("os.listdir", stale_listdir)
    try:
        insp = ml._inspect_lock_path(lock_path, raise_on_error=True)
    finally:
        monkeypatch.undo()

    assert insp.kind == "absent"
    assert not lock_path.exists()

    # 2. Live non-empty directory whose owner file raises ESTALE still raises ESTALE
    #    (and leaves the live lock untouched on disk).
    live_lock = tmp_path / "live_estale.lock"
    lease = acquire_mkdir_lock(live_lock)
    live_owner_path = _owner_file(live_lock, lease.token)

    def estale_live_read(
        path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
    ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
        if path == live_owner_path:
            raise OSError(errno.ESTALE, "Stale file handle on live record", str(path))
        return real_read(path, max_bytes)

    monkeypatch.setattr(ml, "_read_regular_file", estale_live_read)
    try:
        with pytest.raises(OSError) as exc_info:
            ml._inspect_lock_path(live_lock, raise_on_error=True)
    finally:
        monkeypatch.undo()
    assert exc_info.value.errno == errno.ESTALE
    assert live_owner_path.is_file()
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("fault_point", ["lstat", "open", "win_read"])
def test_inspect_win_retries_transient_permission_error_on_owner_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault_point: str
) -> None:
    """
    M2.3: `_inspect_lock_path()` retries transient Windows `PermissionError` (sharing
    violation / `STATUS_DELETE_PENDING`) on owner-record reads (`_win_read_regular_file`,
    plus fallback `os.lstat` and `Path.open`) instead of reporting `"unexpected"`.
    """
    lock_path = tmp_path / f"win_perm_{fault_point}.lock"
    lease = acquire_mkdir_lock(lock_path)
    owner_path = _owner_file(lock_path, lease.token)

    real_lstat = os.lstat
    real_path_open: Callable[..., Any] = Path.open
    real_win_read = ml._win_read_regular_file
    failures_left = [2]

    def flaky_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> os.stat_result:
        if (
            fault_point == "lstat"
            and dir_fd is None
            and Path(path) == owner_path
            and failures_left[0] > 0
        ):
            failures_left[0] -= 1
            raise PermissionError(errno.EACCES, "simulated WinError 32 on rec lstat", str(path))
        if dir_fd is None:
            return real_lstat(path)
        return real_lstat(path, dir_fd=dir_fd)

    def flaky_path_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if fault_point == "open" and self == owner_path and failures_left[0] > 0:
            failures_left[0] -= 1
            raise PermissionError(errno.EACCES, "simulated WinError 32 on rec open", str(self))
        return real_path_open(self, *args, **kwargs)

    def flaky_win_read(
        path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
    ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
        if fault_point == "win_read" and path == owner_path and failures_left[0] > 0:
            failures_left[0] -= 1
            raise PermissionError(errno.EACCES, "simulated WinError 32 on CreateFileW", str(path))
        return real_win_read(path, max_bytes)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ml, "_WIN_RETRY_POLL_S", 0.0)
    if fault_point in {"lstat", "open"}:
        monkeypatch.setattr(ml, "_win_kernel32", lambda: None)
    monkeypatch.setattr("os.lstat", flaky_lstat)
    monkeypatch.setattr(Path, "open", flaky_path_open)
    monkeypatch.setattr(ml, "_win_read_regular_file", flaky_win_read)
    try:
        insp = ml._inspect_lock_path(lock_path, raise_on_error=False)
    finally:
        monkeypatch.undo()

    assert failures_left == [0]
    assert insp.kind == "valid"
    assert insp.token == lease.token
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX EBUSY semantics")
def test_commit_posix_ebusy_onto_consecutive_absent_retries_with_backoff_until_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    L1: POSIX `EBUSY` on `os.rename(stage_dir, lock_path)` onto consecutive `"absent"`
    sleeps with backoff up to `deadline` (Spec Rule 3.3) rather than re-raising immediately,
    while persistent POSIX `EACCES` onto `"absent"` still raises `PermissionError` with hint.
    """
    lock_path = tmp_path / "ebusy_absent.lock"
    real_rename = os.rename
    attempts = [0]
    sleeps: list[float] = []
    now = [500.0]

    def fake_monotonic() -> float:
        return now[0]

    def fake_sleep(dt: float) -> None:
        sleeps.append(dt)
        now[0] += max(0.0, dt)

    # 1. Transient EBUSY (3 failures onto absent, then succeeds on 4th attempt): acquires cleanly!
    def transient_ebusy(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst) == lock_path and attempts[0] < 3:
            attempts[0] += 1
            raise OSError(errno.EBUSY, "Device or resource busy", str(dst))
        if src_dir_fd is None and dst_dir_fd is None:
            return real_rename(src, dst)
        return real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def fixed_jitter() -> float:
        return 1.0

    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    monkeypatch.setattr(ml, "_poll_jitter", fixed_jitter)
    monkeypatch.setattr("os.rename", transient_ebusy)
    try:
        lease = acquire_mkdir_lock(lock_path, timeout=0.5, poll_interval=0.05)
    finally:
        monkeypatch.undo()
    assert attempts == [3]
    # 1st EBUSY retries immediately; 2nd and 3rd sleep poll_interval before succeeding.
    assert len(sleeps) == 2 and all(dt == pytest.approx(0.05) for dt in sleeps)
    assert lease.release() is True

    # 2. Persistent EBUSY onto absent sleeps until deadline and raises LockTimeoutError.
    sleeps.clear()
    attempts[0] = 0

    def persistent_ebusy(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst) == lock_path:
            attempts[0] += 1
            raise OSError(errno.EBUSY, "Device or resource busy", str(dst))
        if src_dir_fd is None and dst_dir_fd is None:
            return real_rename(src, dst)
        return real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    monkeypatch.setattr(ml, "_poll_jitter", fixed_jitter)
    monkeypatch.setattr("os.rename", persistent_ebusy)
    try:
        with pytest.raises(LockTimeoutError) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.2, poll_interval=0.05)
    finally:
        monkeypatch.undo()
    assert exc_info.value.holder_state == "contended"
    assert attempts[0] >= 4
    assert sleeps
    assert list(tmp_path.iterdir()) == []


def test_linux_boot_id_authenticity_rejects_bind_mounts_and_unreadable_mountinfo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    strif-zmyw: `_linux_boot_id_is_authentic()` rejects bind-mounted `/proc/sys/kernel/random/boot_id`
    (both foreign `st_dev` and procfs-on-procfs mountinfo entries), rejects symlinks and
    unreadable `/proc/self/mountinfo`, and permits unrelated OCI read-only `/proc/sys` mounts.
    """
    boot_path = ml._LINUX_BOOT_ID_PATH
    real_lstat = os.lstat
    real_stat = os.stat
    real_read_text = Path.read_text

    boot_dev = [22]
    proc_dev = [22]
    boot_mode = [stat.S_IFREG | 0o444]
    mountinfo_val: list[str | BaseException] = [
        "23 1 0:22 / /proc rw,nosuid,nodev,noexec,relatime - proc proc rw\n"
        "24 23 0:22 /sys /proc/sys ro,nosuid,nodev,noexec,relatime - proc proc rw\n"
    ]

    def fake_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> Any:
        if dir_fd is None and Path(path) == boot_path:
            return SimpleNamespace(st_dev=boot_dev[0], st_mode=boot_mode[0])
        if dir_fd is None:
            return real_lstat(path)
        return real_lstat(path, dir_fd=dir_fd)

    def fake_stat(path: os.PathLike[str] | str, *, dir_fd: int | None = None, **kwargs: Any) -> Any:
        if dir_fd is None and Path(path) == ml._LINUX_PROC_PATH:
            return SimpleNamespace(st_dev=proc_dev[0], st_mode=stat.S_IFDIR | 0o555)
        if dir_fd is None:
            return real_stat(path, **kwargs)
        return real_stat(path, dir_fd=dir_fd, **kwargs)

    def fake_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == ml._LINUX_MOUNTINFO_PATH:
            val = mountinfo_val[0]
            if isinstance(val, BaseException):
                raise val
            return val
        if self == boot_path:
            return "11111111-2222-4333-8444-555555555555\n"
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("os.lstat", fake_lstat)
    monkeypatch.setattr("os.stat", fake_stat)
    monkeypatch.setattr(Path, "read_text", fake_read_text)
    ml._local_boot_id.cache_clear()
    try:
        # 1. Authentic procfs boot_id (including OCI read-only /proc/sys mount) succeeds.
        assert ml._linux_boot_id_is_authentic(boot_path) is True
        assert ml._local_boot_id() == "11111111-2222-4333-8444-555555555555"

        # 2. Foreign st_dev (e.g. ext4/tmpfs bind mount) fails closed -> None.
        boot_dev[0] = 99
        ml._local_boot_id.cache_clear()
        assert ml._linux_boot_id_is_authentic(boot_path) is False
        assert ml._local_boot_id() is None
        boot_dev[0] = 22

        # 3. Same st_dev (procfs-on-procfs bind mount) caught via /proc/self/mountinfo.
        mountinfo_val[0] = (
            "23 1 0:22 / /proc rw,relatime - proc proc rw\n"
            "55 23 0:22 /sys/kernel/random/uuid /proc/sys/kernel/random/boot_id ro - proc proc rw\n"
        )
        ml._local_boot_id.cache_clear()
        assert ml._linux_boot_id_is_authentic(boot_path) is False
        assert ml._local_boot_id() is None

        # 4. Octal-escaped mountinfo entry matching boot_id path also fails closed.
        mountinfo_val[0] = (
            "55 23 0:22 /uuid /proc/sys/kernel/random/boot\\137id ro - proc proc rw\n"
        )
        ml._local_boot_id.cache_clear()
        assert ml._linux_boot_id_is_authentic(boot_path) is False
        assert ml._local_boot_id() is None

        # 5. Unreadable /proc/self/mountinfo fails closed -> None.
        mountinfo_val[0] = PermissionError(errno.EACCES, "denied", "/proc/self/mountinfo")
        ml._local_boot_id.cache_clear()
        assert ml._linux_boot_id_is_authentic(boot_path) is False
        assert ml._local_boot_id() is None

        # 6. Symlink at boot_id fails closed -> None.
        mountinfo_val[0] = "23 1 0:22 / /proc rw - proc proc rw\n"
        boot_mode[0] = stat.S_IFLNK | 0o777
        ml._local_boot_id.cache_clear()
        assert ml._linux_boot_id_is_authentic(boot_path) is False
        assert ml._local_boot_id() is None
    finally:
        ml._local_boot_id.cache_clear()


def test_procfs_status_and_stat_split_strictly_on_newline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    strif-zmyw: `_nstgid_names_only()` and `_linux_boot_time_s()` split strictly on `'\\n'`,
    never `.splitlines()`, so embedded `\\r` / `\\x0b` / `\\u2028` in task names cannot spoof fields.
    """
    for sep in ("\r", "\x0b", "\x0c", "\x1c", "\u2028", "\u2029"):
        spoofed_outer = f"Name:\tfoo{sep}NStgid:\t1\nNStgid:\t4242\t1\n"
        assert ml._nstgid_names_only(spoofed_outer, 1) is False, repr(sep)
        spoofed_missing = f"Name:\tfoo{sep}NStgid:\t1\nState:\tR\n"
        assert ml._nstgid_names_only(spoofed_missing, 1) is None, repr(sep)

    real_read_text = Path.read_text

    def fake_stat_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self.as_posix() == "/proc/stat":
            return "cpu 0 0\rbtime 1\nbtime 1700001234\n"
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fake_stat_text)
    assert ml._linux_boot_time_s() == 1700001234


def test_linux_timens_distinguishes_enoent_from_eacces_and_prefers_thread_self(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    strif-zmyw: `_local_timens()` reads `/proc/thread-self/ns/time` (fallback `/proc/self/ns/time`
    only on `FileNotFoundError`), returns `_TIMENS_UNSUPPORTED` on `ENOENT` (kernel < 5.6),
    and returns `None` on `EACCES`/error so `_probe_owner_liveness()` fails closed.
    """
    readlink_calls: list[str] = []
    responses: dict[str, str | BaseException] = {}

    def fake_readlink(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> str:
        del dir_fd
        key = os.fspath(path)
        readlink_calls.append(key)
        val = responses[key]
        if isinstance(val, BaseException):
            raise val
        return val

    probed: list[object] = []

    def record_probe(pid: object, **_kwargs: object) -> bool:
        probed.append(pid)
        return False

    def fake_pidns(**_kw: object) -> str:
        return ml._INITIAL_PIDNS

    def fake_times(_pid: int, **_kw: object) -> tuple[None, None]:
        return None, None

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("os.readlink", fake_readlink)
    monkeypatch.setattr(platform, "node", lambda: "worker-01.example")
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: _LINUX_BOOT_ID)
    monkeypatch.setattr(ml, "_local_pidns", fake_pidns)
    monkeypatch.setattr(ml, "_procfs_is_own_pidns", lambda: True)
    monkeypatch.setattr(ml, "_process_identity_times", fake_times)
    monkeypatch.setattr(ml, "_probe_local_pid", record_probe)

    base_owner: dict[str, object] = {
        "pid": 4242,
        "host": "worker-01.example",
        "machine_id": "a" * 32,
        "boot_id": _LINUX_BOOT_ID,
        "pidns": ml._INITIAL_PIDNS,
        "timens": None,
        "create_time": None,
        "start_ticks": None,
    }

    # (a) EACCES on /proc/thread-self/ns/time does NOT fall back and fails closed even for timens=None.
    responses.clear()
    responses["/proc/thread-self/ns/time"] = PermissionError(errno.EACCES, "denied")
    responses["/proc/self/ns/time"] = "time:[4026531834]"
    readlink_calls.clear()
    assert ml._local_timens() is None
    assert readlink_calls == ["/proc/thread-self/ns/time"]
    assert ml._probe_owner_liveness({**base_owner, "timens": None}) is None
    assert ml._probe_owner_liveness({**base_owner, "timens": "time:[4026531834]"}) is None
    assert ml._build_owner_identity()["timens"] is None
    assert probed == []

    # (b) ENOENT on both paths (kernel < 5.6) returns _TIMENS_UNSUPPORTED, emits None in JSON,
    #     and matches owner["timens"] is None (while rejecting non-null timens).
    responses["/proc/thread-self/ns/time"] = FileNotFoundError(errno.ENOENT, "missing")
    responses["/proc/self/ns/time"] = FileNotFoundError(errno.ENOENT, "missing")
    readlink_calls.clear()
    assert ml._local_timens() == ml._TIMENS_UNSUPPORTED
    assert readlink_calls == ["/proc/thread-self/ns/time", "/proc/self/ns/time"]
    assert ml._build_owner_identity()["timens"] is None
    assert ml._probe_owner_liveness({**base_owner, "timens": "time:[4026531834]"}) is None
    assert ml._probe_owner_liveness({**base_owner, "timens": None}) is False
    assert probed == [4242]

    # (c) ENOENT on thread-self falls back to /proc/self/ns/time; real "time:[...]" matches
    #     identical timens and fails closed on mismatch or None.
    probed.clear()
    responses["/proc/thread-self/ns/time"] = FileNotFoundError(errno.ENOENT, "missing")
    responses["/proc/self/ns/time"] = "time:[4026531834]"
    assert ml._local_timens() == "time:[4026531834]"
    assert ml._build_owner_identity()["timens"] == "time:[4026531834]"
    assert ml._probe_owner_liveness({**base_owner, "timens": None}) is None
    assert ml._probe_owner_liveness({**base_owner, "timens": "time:[9999999999]"}) is None
    assert ml._probe_owner_liveness({**base_owner, "timens": "time:[4026531834]"}) is False
    assert probed == [4242]


def test_win_read_regular_file_kernel32_handle_verification_and_error_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    strif-ic5k: `_win_read_regular_file()` opens via `CreateFileW` with
    `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` and `FILE_FLAG_OPEN_REPARSE_POINT`,
    verifies attributes and size via `GetFileInformationByHandle`, reads bounded chunks via
    `ReadFile`, maps Win32 error codes accurately, and always closes handles.
    """
    sample_path = tmp_path / "owner-sample.json"
    invalid_handle = ctypes.c_void_p(-1).value
    live_handle = 0x0000_0001_0000_0077
    last_error_box = [0]
    create_calls: list[tuple[Any, ...]] = []
    closed_handles: list[int] = []

    state: dict[str, Any] = {
        "open_err": 0,
        "info_ok": True,
        "info_err": 0,
        "attrs": 0x80,  # FILE_ATTRIBUTE_NORMAL
        "size": 0,
        "chunks": [],
        "read_err": 0,
    }

    def _noop_zero(*_args: Any) -> int:
        return 0

    def _noop_one(*_args: Any) -> int:
        return 1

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
            self.GetTickCount64 = _FakeFn(_noop_one)
            self.OpenProcess = _FakeFn(_noop_zero)
            self.WaitForSingleObject = _FakeFn(_noop_zero)
            self.GetExitCodeProcess = _FakeFn(_noop_zero)
            self.GetProcessTimes = _FakeFn(_noop_zero)
            self.CreateFileW = _FakeFn(self._create_file)
            self.GetFileInformationByHandle = _FakeFn(self._get_file_info)
            self.ReadFile = _FakeFn(self._read_file)
            self.CloseHandle = _FakeFn(self._close_handle)
            self.FlushFileBuffers = _FakeFn(_noop_one)

        def _create_file(self, *args: Any) -> Any:
            create_calls.append(args)
            if state["open_err"]:
                last_error_box[0] = state["open_err"]
                return invalid_handle
            return live_handle

        def _get_file_info(self, handle: int, info_ptr: Any) -> int:
            assert handle == live_handle
            if not state["info_ok"]:
                last_error_box[0] = state["info_err"]
                return 0
            ct_any: Any = ctypes
            info_cls: Any = ml._win_by_handle_file_info_cls()
            info: Any = ct_any.cast(info_ptr, ct_any.POINTER(info_cls)).contents
            info.dwFileAttributes = state["attrs"]
            size = int(state["size"])
            info.nFileSizeHigh = (size >> 32) & 0xFFFF_FFFF
            info.nFileSizeLow = size & 0xFFFF_FFFF
            return 1

        def _read_file(self, handle: int, buf: Any, to_read: int, nread_ptr: Any, _ovl: Any) -> int:
            assert handle == live_handle
            if state["read_err"]:
                last_error_box[0] = state["read_err"]
                return 0
            chunks: list[bytes] = state["chunks"]
            nread = ctypes.cast(nread_ptr, ctypes.POINTER(ctypes.c_uint32)).contents
            if not chunks:
                nread.value = 0
                return 1
            chunk = chunks.pop(0)
            if len(chunk) > to_read:
                chunks.insert(0, chunk[to_read:])
                chunk = chunk[:to_read]
            ctypes.memmove(buf, chunk, len(chunk))
            nread.value = len(chunk)
            return 1

        def _close_handle(self, handle: int) -> int:
            closed_handles.append(handle)
            return 1

    fake_k32 = _FakeKernel32()

    def _fake_windll(_name: str, *, use_last_error: bool = False) -> _FakeKernel32:
        del use_last_error
        return fake_k32

    def _fake_set_last_error(code: int) -> None:
        last_error_box[0] = code

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", _fake_windll, raising=False)
    monkeypatch.setattr(ctypes, "set_last_error", _fake_set_last_error, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error_box[0], raising=False)
    ml._win_kernel32.cache_clear()
    try:
        # 1. Success across multiple ReadFile chunks + exact flags + CloseHandle.
        state["size"] = 11
        state["chunks"] = [b'{"ok":', b"true}"]
        status, data = ml._win_read_regular_file(sample_path, max_bytes=64)
        assert (status, data) == ("ok", b'{"ok":true}')
        assert closed_handles == [live_handle]
        assert len(create_calls) == 1
        _p, access, share, _sa, disp, flags, _tmpl = create_calls[0]
        assert access == ml._WIN_GENERIC_READ
        assert share == ml._WIN_FILE_SHARE_ALL
        assert disp == ml._WIN_OPEN_EXISTING
        assert flags & ml._WIN_FILE_FLAG_OPEN_REPARSE_POINT

        # 2. Reparse point rejected immediately on handle inspection + CloseHandle.
        state["attrs"] = ml._FILE_ATTRIBUTE_REPARSE_POINT
        assert ml._win_read_regular_file(sample_path, max_bytes=64) == ("invalid", None)
        assert closed_handles[-1] == live_handle

        # 3. Directory rejected immediately on handle inspection + CloseHandle.
        state["attrs"] = ml._WIN_FILE_ATTRIBUTE_DIRECTORY
        assert ml._win_read_regular_file(sample_path, max_bytes=64) == ("invalid", None)
        assert closed_handles[-1] == live_handle

        # 4. Oversized file via 64-bit nFileSizeHigh/nFileSizeLow rejected.
        state["attrs"] = 0x80
        state["size"] = (1 << 32) + 5
        assert ml._win_read_regular_file(sample_path, max_bytes=64) == ("oversized", None)
        assert closed_handles[-1] == live_handle

        # 5. Oversized file growing during ReadFile rejected even when reported size <= max_bytes.
        state["size"] = 8
        state["chunks"] = [b"x" * 10, b"y" * 10]
        assert ml._win_read_regular_file(sample_path, max_bytes=15) == ("oversized", None)
        assert closed_handles[-1] == live_handle

        # 6. Win32 error mapping: FILE_NOT_FOUND / PATH_NOT_FOUND -> FileNotFoundError.
        for err in (ml._WIN_ERROR_FILE_NOT_FOUND, ml._WIN_ERROR_PATH_NOT_FOUND):
            state["open_err"] = err
            with pytest.raises(FileNotFoundError):
                ml._win_read_regular_file(sample_path, max_bytes=64)

        # 7. Win32 error mapping: ACCESS_DENIED / SHARING_VIOLATION -> PermissionError.
        for err in (ml._WIN_ERROR_ACCESS_DENIED, ml._WIN_ERROR_SHARING_VIOLATION):
            state["open_err"] = err
            with pytest.raises(PermissionError):
                ml._win_read_regular_file(sample_path, max_bytes=64)

        # 8. Other Win32 errors -> OSError, and ReadFile failure still closes handle.
        state["open_err"] = 23  # ERROR_CRC
        with pytest.raises(OSError):
            ml._win_read_regular_file(sample_path, max_bytes=64)

        state["open_err"] = 0
        state["size"] = 4
        state["read_err"] = 23
        before_close = len(closed_handles)
        with pytest.raises(OSError):
            ml._win_read_regular_file(sample_path, max_bytes=64)
        assert len(closed_handles) == before_close + 1
    finally:
        ml._win_kernel32.cache_clear()


def test_win_wait_for_single_object_detects_exit_code_259_and_handles_synchronize_denial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    strif-ic5k: `_platform_pid_info()` on Windows requests `QUERY_LIMITED | SYNCHRONIZE` first
    and checks `WaitForSingleObject(handle, 0) == WAIT_OBJECT_0` so a dead process whose exit
    code is literally `259` (`STILL_ACTIVE`) is detected as dead, while `ERROR_ACCESS_DENIED`
    on `SYNCHRONIZE` gracefully falls back to `PROCESS_QUERY_LIMITED_INFORMATION`.
    """
    win_handle = 0x0000_0001_0000_0088
    last_error_box = [0]
    open_accesses: list[int] = []
    wait_calls: list[int] = []
    closed_handles: list[int] = []

    mode: dict[str, Any] = {
        "deny_sync": False,
        "deny_query": False,
        "wait_result": ml._WIN_WAIT_OBJECT_0,
        "exit_code": ml._WIN_STILL_ACTIVE,  # literal 259!
    }

    def _noop_zero(*_args: Any) -> int:
        return 0

    def _noop_one(*_args: Any) -> int:
        return 1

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
            self.GetTickCount64 = _FakeFn(_noop_one)
            self.OpenProcess = _FakeFn(self._open_process)
            self.WaitForSingleObject = _FakeFn(self._wait)
            self.GetExitCodeProcess = _FakeFn(self._get_exit_code)
            self.GetProcessTimes = _FakeFn(self._get_process_times)
            self.CreateFileW = _FakeFn(_noop_zero)
            self.GetFileInformationByHandle = _FakeFn(_noop_zero)
            self.ReadFile = _FakeFn(_noop_zero)
            self.CloseHandle = _FakeFn(self._close)
            self.FlushFileBuffers = _FakeFn(_noop_one)

        def _open_process(self, access: int, _inherit: int, _pid: int) -> int:
            open_accesses.append(access)
            if (access & ml._WIN_SYNCHRONIZE) and mode["deny_sync"]:
                last_error_box[0] = ml._WIN_ERROR_ACCESS_DENIED
                return 0
            if mode["deny_query"]:
                last_error_box[0] = ml._WIN_ERROR_ACCESS_DENIED
                return 0
            return win_handle

        def _wait(self, handle: int, timeout_ms: int) -> int:
            assert handle == win_handle and timeout_ms == 0
            wait_calls.append(handle)
            return int(mode["wait_result"])

        def _get_exit_code(self, handle: int, code_ptr: Any) -> int:
            assert handle == win_handle
            ctypes.cast(code_ptr, ctypes.POINTER(ctypes.c_uint32)).contents.value = int(
                mode["exit_code"]
            )
            return 1

        def _get_process_times(self, handle: int, c_ptr: Any, _e: Any, _k: Any, _u: Any) -> int:
            assert handle == win_handle
            ft_val = int((1700000000.5 + 11644473600.0) * 10_000_000)
            ctypes.cast(c_ptr, ctypes.POINTER(ctypes.c_uint64)).contents.value = ft_val
            return 1

        def _close(self, handle: int) -> int:
            closed_handles.append(handle)
            return 1

    fake_k32 = _FakeKernel32()

    def _fake_windll(_name: str, *, use_last_error: bool = False) -> _FakeKernel32:
        del use_last_error
        return fake_k32

    def _fake_set_last_error(code: int) -> None:
        last_error_box[0] = code

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", _fake_windll, raising=False)
    monkeypatch.setattr(ctypes, "set_last_error", _fake_set_last_error, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error_box[0], raising=False)
    ml._win_kernel32.cache_clear()
    try:
        # 1. Exited process with literal exit code 259 (STILL_ACTIVE) is proven dead via WAIT_OBJECT_0.
        assert ml._platform_pid_info(4242) == (False, None, None)
        assert open_accesses == [ml._WIN_PROCESS_QUERY_LIMITED_INFORMATION | ml._WIN_SYNCHRONIZE]
        assert wait_calls == [win_handle]
        assert closed_handles == [win_handle]

        # 2. ACCESS_DENIED on SYNCHRONIZE falls back to PROCESS_QUERY_LIMITED_INFORMATION without
        #    calling WaitForSingleObject and still extracts GetProcessTimes cleanly.
        open_accesses.clear()
        wait_calls.clear()
        mode["deny_sync"] = True
        info = ml._platform_pid_info(4242)
        assert info is not None and info[0] is True
        assert info[1] is not None and abs(info[1] - 1700000000.5) < 1e-3
        assert open_accesses == [
            ml._WIN_PROCESS_QUERY_LIMITED_INFORMATION | ml._WIN_SYNCHRONIZE,
            ml._WIN_PROCESS_QUERY_LIMITED_INFORMATION,
        ]
        assert wait_calls == []
        assert closed_handles[-1] == win_handle

        # 3. ACCESS_DENIED on both -> fail closed as alive (True, None, None).
        open_accesses.clear()
        mode["deny_query"] = True
        assert ml._platform_pid_info(4242) == (True, None, None)
        assert len(open_accesses) == 2
    finally:
        ml._win_kernel32.cache_clear()


@pytest.mark.skipif(sys.platform != "win32", reason="requires real Win32 CreateFileW")
def test_win_read_regular_file_live_on_windows(tmp_path: Path) -> None:
    """Exercise real Win32 CreateFileW + GetFileInformationByHandle + ReadFile on Windows."""
    reg = tmp_path / "owner.json"
    reg.write_bytes(b'{"hello":"win32"}')
    assert ml._win_read_regular_file(reg, max_bytes=64) == ("ok", b'{"hello":"win32"}')
    assert ml._win_read_regular_file(reg, max_bytes=4) == ("oversized", None)

    subdir = tmp_path / "a_dir"
    subdir.mkdir()
    assert ml._win_read_regular_file(subdir, max_bytes=64) == ("invalid", None)

    with pytest.raises(FileNotFoundError):
        ml._win_read_regular_file(tmp_path / "missing.json", max_bytes=64)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX umask and mode bits")
def test_lock_and_locktmp_dirs_are_never_world_writable_under_umask_000(tmp_path: Path) -> None:
    """strif-165v: `0o775` dir creation keeps `.locktmp` and `<lock>` non-world-writable even at umask 0."""
    lock_path = tmp_path / "umask_zero.lock"
    old_umask = os.umask(0)
    try:
        locktmp = ml._ensure_locktmp_dir(lock_path)
        assert not (os.lstat(locktmp).st_mode & stat.S_IWOTH)
        lease = acquire_mkdir_lock(lock_path, timeout=0.0)
        try:
            assert not (os.lstat(lock_path).st_mode & stat.S_IWOTH)
        finally:
            assert lease.release() is True
    finally:
        os.umask(old_umask)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX O_NOFOLLOW")
def test_bsd_nofollow_emlink_treated_as_symlink_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """strif-165v: FreeBSD `EMLINK` (and NetBSD `EFTYPE`) from `O_NOFOLLOW` are treated like `ELOOP`."""
    lock_path = tmp_path / "bsd_emlink.lock"
    lease = acquire_mkdir_lock(lock_path)
    owner_path = _owner_file(lock_path, lease.token)
    real_open = os.open

    def emlink_on_target(target: Path) -> Any:
        def wrapped(
            path: os.PathLike[str] | str,
            flags: int,
            mode: int = 0o777,
            *,
            dir_fd: int | None = None,
        ) -> int:
            if Path(path) == target:
                raise OSError(errno.EMLINK, "simulated FreeBSD O_NOFOLLOW symlink", os.fspath(path))
            if dir_fd is None:
                return real_open(path, flags, mode)
            return real_open(path, flags, mode, dir_fd=dir_fd)

        return wrapped

    # 1. `_read_regular_file` treats EMLINK on owner file as non-fatal `"invalid"`, so
    #    `_inspect_lock_path(..., raise_on_error=True)` classifies it as `"unexpected"`.
    monkeypatch.setattr("os.open", emlink_on_target(owner_path))
    assert ml._read_regular_file(owner_path) == ("invalid", None)
    insp = ml._inspect_lock_path(lock_path, raise_on_error=True)
    assert insp.kind == "unexpected"

    # 2. `_inspect_lock_path` treats EMLINK from `os.lstat` as `not_a_dir`.
    real_lstat = os.lstat

    def emlink_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> os.stat_result:
        if Path(path) == lock_path:
            raise OSError(errno.EMLINK, "simulated EMLINK", os.fspath(path))
        return real_lstat(path) if dir_fd is None else real_lstat(path, dir_fd=dir_fd)

    monkeypatch.setattr("os.lstat", emlink_lstat)
    assert ml._inspect_lock_path(lock_path, raise_on_error=True).kind == "not_a_dir"
    assert ml._touch_dir_nofollow(lock_path) is False

    monkeypatch.undo()
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


def test_timing_rejects_bool_and_timeout_max_and_does_not_mutate_global_random(
    tmp_path: Path,
) -> None:
    """
    strif-165v: `_validate_timing()` rejects `bool` and values `> threading.TIMEOUT_MAX`,
    and contended backoff jitter never advances global `random.getstate()`.
    """
    lock_path = tmp_path / "timing_prng.lock"
    for bad_timeout, bad_poll in (
        (True, 0.05),
        (False, 0.05),
        (0.1, True),
        (0.1, False),
        (threading.TIMEOUT_MAX + 1.0, 0.05),
        (0.1, threading.TIMEOUT_MAX + 1.0),
    ):
        with pytest.raises(ValueError):
            acquire_mkdir_lock(lock_path, timeout=bad_timeout, poll_interval=bad_poll)

    # Contended acquisition sleeps with jitter without mutating global `random` state.
    holder = acquire_mkdir_lock(lock_path)
    try:
        random.seed(123456)
        state_before = random.getstate()
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.04, poll_interval=0.005)
        assert random.getstate() == state_before
    finally:
        assert holder.release() is True
    assert list(tmp_path.iterdir()) == []


def test_prune_expired_sidecars_caps_work_per_acquire_and_drains_across_passes(
    tmp_path: Path,
) -> None:
    """strif-165v: `_prune_expired_sidecars()` caps per-call work to 64 expired entries."""
    lock_path = tmp_path / "prune_cap.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    now_s = time.time() + 1000.0
    total = 80
    for i in range(total):
        tok = f"20260101T000000Z-{i:06d}-cap{i:03d}"
        if i % 2 == 0:
            stage = locktmp / f"stage-{tok}"
            stage.mkdir()
            (stage / f"{LOCK_OWNER_FILE_PREFIX}{tok}.json").write_bytes(b"")
        else:
            (locktmp / f"retire-{tok}.json").write_bytes(b"")

    assert len(list(locktmp.iterdir())) == total
    # Pass 1 processes at most 64 expired candidates, leaving 16 for the next acquire.
    assert ml._prune_expired_sidecars(lock_path, 300.0, now_s=now_s) is True
    remaining = len(list(locktmp.iterdir()))
    assert remaining == total - ml._MAX_PRUNE_CANDIDATES_PER_ACQUIRE

    # Pass 2 drains the remaining 16 and removes the now-empty `.locktmp/` directory.
    assert ml._prune_expired_sidecars(lock_path, 300.0, now_s=now_s) is True
    assert not locktmp.exists()


def test_serialize_in_process_release_resets_after_native_c_fork(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """strif-165v: `_serialize_in_process_release()` resets `_RELEASE_LOCKS` if PID changed via C fork."""
    lock_path = tmp_path / "native_fork.lock"
    stale_key = "stale-from-parent"
    stale_lock = threading.RLock()
    ml._RELEASE_LOCKS[stale_key] = (stale_lock, 1)
    monkeypatch.setattr(ml, "_release_locks_pid", os.getpid() + 1)
    try:
        with ml._serialize_in_process_release(lock_path):
            assert stale_key not in ml._RELEASE_LOCKS
            assert ml._release_locks_pid == os.getpid()
        assert ml._RELEASE_LOCKS == {}
    finally:
        ml._RELEASE_LOCKS.pop(stale_key, None)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sticky-parent semantics")
def test_sticky_parent_reclaim_fails_closed_when_own_uid_equals_linux_overflowuid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    strif-165v: On Linux under a sticky parent (`S_ISVTX`), `_reclaim_dead_lock()` fails closed
    when `own_uid == /proc/sys/kernel/overflowuid` even if `insp.uid == own_uid`.
    """
    lock_path = tmp_path / "sticky_overflow.lock"
    dead_token = _tok("sticky-overflow")
    _write_owner_record(lock_path, _dead_owner_record(dead_token, lock_name=lock_path.name))
    insp = ml._inspect_lock_path(lock_path)
    assert insp.kind == "valid"

    def _always_sticky(_path: Path) -> bool:
        return True

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ml, "_parent_is_sticky", _always_sticky)
    monkeypatch.setattr(ml, "_linux_overflow_uid", lambda: 65534)

    overflow_insp = dataclasses.replace(insp, uid=65534)
    assert ml._reclaim_dead_lock(lock_path, overflow_insp, own_uid=65534) == "denied"
    assert lock_path.is_dir()

    # Non-overflow same UID under sticky parent is still reclaimed normally.
    mapped_insp = dataclasses.replace(insp, uid=1000)
    assert ml._reclaim_dead_lock(lock_path, mapped_insp, own_uid=1000) == "reclaimed"
    assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []


#
# ---- Review Q1, Q3, Q5, Q6 Regression Tests ----


def test_q1_linux_create_time_only_never_judges_live_holder_dead_after_btime_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Review Q1: On Linux, a record with `create_time` and `start_ticks=None` may confirm a live
    process within tolerance or return `None` (`unknown`), NEVER `False` (`dead`), because
    `/proc/stat` `btime` shifts with forward NTP/wall-clock steps. Our own Linux writer never
    emits `create_time` without `start_ticks`.
    """
    lock_path = tmp_path / "q1_btime_step.lock"
    real_read_text = Path.read_text
    btime_box = [1000]
    proc_stat_line = "4242 (worker) S " + " ".join(["0"] * 18) + " 500 0 0"

    def fake_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        s = self.as_posix()
        if s == "/proc/stat":
            return f"cpu  0 0 0 0\nbtime {btime_box[0]}\n"
        if s == "/proc/4242/stat":
            return proc_stat_line
        return real_read_text(self, *args, **kwargs)

    def _fake_sysconf(_name: str | int) -> int:
        return 100

    def _initial_pidns(**_kw: bool) -> str:
        return cast(str, ml._INITIAL_PIDNS)

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "node", lambda: "worker-q1.example")
    monkeypatch.setattr(ml, "_procfs_is_own_pidns", lambda: True)
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: _LINUX_BOOT_ID)
    monkeypatch.setattr(ml, "_local_pidns", _initial_pidns)
    monkeypatch.setattr(ml, "_local_timens", lambda: ml._TIMENS_UNSUPPORTED)
    monkeypatch.setattr(Path, "read_text", fake_read_text)
    monkeypatch.setattr(os, "sysconf", _fake_sysconf, raising=False)

    # Recorded create_time at pre-step btime=1000 + 500/100 = 1005.0, with start_ticks=None.
    owner: dict[str, object] = {
        "host": "worker-q1.example",
        "pid": 4242,
        "machine_id": "a" * 32,
        "boot_id": _LINUX_BOOT_ID,
        "pidns": ml._INITIAL_PIDNS,
        "timens": None,
        "start_ticks": None,
        "create_time": 1005.0,
    }
    tok = ml._new_lock_token()
    _write_owner_record(
        lock_path,
        {"format": LOCK_FORMAT_VERSION, "lock_name": lock_path.name, "token": tok, "owner": owner},
    )

    # 1. Before forward clock step: create_time matches -> alive (True) and holder_state="running".
    assert ml._probe_owner_liveness(owner, lock_path=lock_path, token=tok) is True
    with pytest.raises(LockTimeoutError) as before_exc:
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert before_exc.value.holder_state == "running"

    # 2. Forward +2s btime step: live holder MUST be unknown (None), NEVER reclaimed as dead!
    btime_box[0] = 1002
    assert ml._probe_owner_liveness(owner, lock_path=lock_path, token=tok) is None
    with pytest.raises(LockTimeoutError) as after_exc:
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert after_exc.value.holder_state == "unknown"
    assert _owner_file(lock_path, tok).is_file()

    # 3. Our own Linux writer never emits `create_time` when `start_ticks` is None.
    def _ct_without_ticks(_pid: int, **_kw: bool) -> tuple[float | None, int | None]:
        return 1005.0, None

    monkeypatch.setattr(ml, "_process_identity_times", _ct_without_ticks)
    own = ml._build_owner_identity()
    assert own["start_ticks"] is None
    assert own["create_time"] is None

    assert release_mkdir_lock(lock_path, token=tok) is True
    assert list(tmp_path.iterdir()) == []


def test_q3_cloned_vm_earlier_boot_requires_local_fs_and_token_before_boot_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Review Q3: Earlier-boot reclaim requires BOTH a verified local non-shared filesystem AND a
    token timestamp strictly before `my_boot_time - 60s`, preventing cloned VMs with a baked
    machine ID from taking each other's live locks.
    """
    # 1. Token timestamp parsing & Windows drive-root validation.
    parsed = ml._parse_token_timestamp_utc("20200102T030405Z-500000-abc123")
    assert parsed is not None
    assert abs(parsed - 1577934245.5) < 1e-6
    assert ml._parse_token_timestamp_utc("not-a-token") is None
    assert ml._parse_token_timestamp_utc("20200230T000000Z-000000-badcal") is None

    assert ml._win_drive_root(Path(r"C:\work\app.lock")) == "C:\\"
    assert ml._win_drive_root(Path(r"\\?\D:\work\app.lock")) == "D:\\"
    assert ml._win_drive_root(Path(r"\\server\share\app.lock")) is None
    assert ml._win_drive_root(Path(r"\\?\UNC\server\share\app.lock")) is None

    # 2. Live host boot-time helper returns a plausible Unix timestamp < now on Linux/macOS/Windows.
    live_boot = ml._get_current_boot_time_utc()
    assert live_boot is not None and 0 < live_boot <= time.time() + 1.0

    # 3. Platform local-FS verifier unit checks (Linux statfs + mountinfo, macOS statfs, Windows).
    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "linux")
        magic_box = [0xEF53]  # EXT4_SUPER_MAGIC
        mountinfo_box: list[str | None] = [
            "29 1 254:0 / /my\\040work rw,relatime shared:1 - ext4 /dev/vda1 rw\n"
        ]

        def fake_linux_statfs(_path: bytes, buf: Any) -> int:
            ctypes.c_ulong.from_buffer(buf).value = magic_box[0]
            return 0

        fake_linux_libc = SimpleNamespace(statfs=fake_linux_statfs, statfs64=fake_linux_statfs)

        def _fake_cdll(*_args: Any, **_kwargs: Any) -> SimpleNamespace:
            return fake_linux_libc

        m.setattr(ctypes, "CDLL", _fake_cdll)
        m.setattr(ml, "_read_proc_mountinfo", lambda: mountinfo_box[0])

        def fake_mount_id(_path: Path) -> str:
            return "29"

        m.setattr(ml, "_linux_mount_id", fake_mount_id)
        assert ml._is_verified_local_filesystem(tmp_path) is True
        magic_box[0] = 0x01021994  # TMPFS_MAGIC
        mountinfo_box[0] = "29 1 254:0 / /tmp rw,nosuid - tmpfs tmpfs rw\n"
        assert ml._is_verified_local_filesystem(tmp_path) is True
        for non_local_magic in (0x6969, 0xFF534D42, 0x65735546, 0x794C7630, 0x01021997):
            # NFS, SMB2, FUSE/virtiofs, overlayfs, 9p -> all fail closed!
            magic_box[0] = non_local_magic
            mountinfo_box[0] = "29 1 254:0 / / rw - ext4 /dev/vda1 rw\n"
            assert ml._is_verified_local_filesystem(tmp_path) is False

        # strif-urp7 regression: passthrough filesystems (e.g. QEMU v9fs/9p) forward host
        # `statfs` magic (0xEF53 ext4), so `/proc/self/mountinfo` fstype must also be local.
        magic_box[0] = 0xEF53
        for non_local_fstype in (
            "9p",
            "virtiofs",
            "fuse.sshfs",
            "fuse.bindfs",
            "nfs4",
            "cifs",
            "overlay",
            "shiftfs",
        ):
            mountinfo_box[0] = (
                f"29 1 254:0 / /mnt/share rw,relatime shared:4 - {non_local_fstype} share rw\n"
            )
            assert ml._is_verified_local_filesystem(tmp_path) is False

        # Missing/unreadable mountinfo, unmatched mount ID, or malformed line fail closed.
        mountinfo_box[0] = None
        assert ml._is_verified_local_filesystem(tmp_path) is False
        mountinfo_box[0] = "30 1 254:0 / / rw - ext4 /dev/vda1 rw\n"
        assert ml._is_verified_local_filesystem(tmp_path) is False
        mountinfo_box[0] = "29 1 254:0 / / rw no_separator ext4 /dev/vda1 rw\n"
        assert ml._is_verified_local_filesystem(tmp_path) is False

        # btrfs: mountinfo lists the superblock's device, never a subvolume's own `st_dev`.
        magic_box[0] = 0x9123683E
        mountinfo_box[0] = "29 1 0:99999 / / rw - btrfs /dev/vda1 rw,subvol=/\n"
        assert ml._is_verified_local_filesystem(tmp_path) is True

    if sys.platform.startswith("linux"):
        assert ml._linux_mount_fstype(tmp_path)

    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "darwin")
        flags_box = [ml._MACOS_MNT_LOCAL]
        fstype_box = [b"apfs"]

        def fake_macos_statfs(_path: bytes, buf: Any) -> int:
            struct.pack_into("@I", buf, ml._MACOS_STATFS64_FLAGS_OFFSET, flags_box[0])
            ft = fstype_box[0].ljust(ml._MACOS_STATFS64_FSTYPE_LEN, b"\x00")
            buf[
                ml._MACOS_STATFS64_FSTYPE_OFFSET : ml._MACOS_STATFS64_FSTYPE_OFFSET
                + ml._MACOS_STATFS64_FSTYPE_LEN
            ] = ft
            return 0

        fake_mac_libc = SimpleNamespace(statfs64=fake_macos_statfs)
        m.setattr(ml, "_macos_libc", lambda: fake_mac_libc)
        assert ml._is_verified_local_filesystem(tmp_path) is True
        flags_box[0] = 0  # not MNT_LOCAL
        assert ml._is_verified_local_filesystem(tmp_path) is False
        flags_box[0] = ml._MACOS_MNT_LOCAL
        fstype_box[0] = b"smbfs"
        assert ml._is_verified_local_filesystem(tmp_path) is False
        fstype_box[0] = b"macfuse"
        assert ml._is_verified_local_filesystem(tmp_path) is False

    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "win32")
        drive_type_box = [ml._WIN_DRIVE_FIXED]

        def _fake_drive_type(_root: str) -> int:
            return drive_type_box[0]

        fake_k32 = SimpleNamespace(GetDriveTypeW=_fake_drive_type)
        m.setattr(ml, "_win_kernel32", lambda: fake_k32)
        assert ml._is_verified_local_filesystem(Path(r"C:\work\a.lock")) is True
        assert ml._is_verified_local_filesystem(Path(r"\\server\share\a.lock")) is False
        drive_type_box[0] = 4  # DRIVE_REMOTE
        assert ml._is_verified_local_filesystem(Path(r"Z:\work\a.lock")) is False

    # 4. End-to-end acquisition matrix: cloned VM vs non-local FS vs genuine earlier boot + 60s edge.
    lock_path = tmp_path / "q3_clone.lock"
    boot_time = 1_700_000_000.0
    local_fs_box = [True]

    def _no_pidns(**_kw: bool) -> None:
        return None

    def _check_local_fs(_path: Path) -> bool:
        return local_fs_box[0]

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "node", lambda: "clone-vm.example")
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: _MACOS_BOOT_ID)
    monkeypatch.setattr(ml, "_local_pidns", _no_pidns)
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _check_local_fs)
    monkeypatch.setattr(ml, "_get_current_boot_time_utc", lambda: boot_time)

    def _tok_at(unix_s: float, tag: str) -> str:
        from datetime import UTC, datetime

        dt = datetime.fromtimestamp(unix_s, tz=UTC)
        return f"{dt:%Y%m%dT%H%M%SZ}-{dt.microsecond:06d}-{tag}"

    owner_diff_boot: dict[str, object] = {
        "host": "clone-vm.example",
        "pid": os.getpid(),
        "machine_id": "a" * 32,
        "boot_id": _EARLIER_BOOT_ID,
        "pidns": None,
        "timens": None,
        "start_ticks": None,
        "create_time": None,
    }

    # (a) Cloned VM: different boot_id + recent token (within 60s or after boot) on local FS -> unknown!
    for label, ts in (("afterboot", boot_time + 10.0), ("margin59", boot_time - 59.0)):
        tok = _tok_at(ts, label)
        _write_owner_record(
            lock_path,
            {
                "format": LOCK_FORMAT_VERSION,
                "lock_name": lock_path.name,
                "token": tok,
                "owner": owner_diff_boot,
            },
        )
        assert ml._probe_owner_liveness(owner_diff_boot, lock_path=lock_path, token=tok) is None
        with pytest.raises(LockTimeoutError) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert exc_info.value.holder_state == "unknown"
        assert release_mkdir_lock(lock_path, token=tok) is True

    # (b) Non-local FS: different boot_id + old token (< boot_time - 60s) -> unknown (NOT reclaimed)!
    local_fs_box[0] = False
    old_tok = _tok_at(boot_time - 61.0, "oldnonlocal")
    _write_owner_record(
        lock_path,
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": lock_path.name,
            "token": old_tok,
            "owner": owner_diff_boot,
        },
    )
    assert ml._probe_owner_liveness(owner_diff_boot, lock_path=lock_path, token=old_tok) is None
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert exc_info.value.holder_state == "unknown"

    # (c) Verified local FS + old token (< boot_time - 60s) -> proven dead & reclaimed!
    local_fs_box[0] = True
    assert ml._probe_owner_liveness(owner_diff_boot, lock_path=lock_path, token=old_tok) is False
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "foreign_name",
    [".DS_Store", "Thumbs.db", ".nfs000000000001", "foreign.tmp"],
)
def test_q5_release_retires_owner_despite_foreign_sibling_entries(
    tmp_path: Path, foreign_name: str
) -> None:
    """
    Review Q5: Foreign entries inside `<lock>/` must never prevent retiring `owner-<token>.json`.
    Release retires the token record, marks the handle released, cleans `.locktmp/`, and raises
    a clear `OSError` naming the remaining foreign entry so transient junk self-heals.
    """
    # 1. Split MkdirLock.release() retires owner file and marks handle released despite foreign entry.
    lock_a = tmp_path / f"split_{foreign_name.lstrip('.')}.lock"
    lease = acquire_mkdir_lock(lock_a, timeout=0.5)
    foreign_path = lock_a / foreign_name
    foreign_path.write_bytes(b"junk")

    with pytest.raises(OSError) as exc_info:
        lease.release()
    assert foreign_name in str(exc_info.value)
    assert "retired" in str(exc_info.value)
    assert lease.released is True
    assert not _owner_file(lock_a, lease.token).exists()
    assert not _locktmp(lock_a).exists()
    # Second release call returns False (already released) rather than re-failing.
    assert lease.release() is False

    # Once the foreign entry vanishes (e.g. transient .nfs*), empty <lock> self-heals on acquire.
    foreign_path.unlink()
    reacquired = acquire_mkdir_lock(lock_a, timeout=0.5)
    assert reacquired.release() is True

    # 2. Operator release_mkdir_lock(token=...) also retires owner file despite foreign sibling.
    lock_b = tmp_path / f"op_{foreign_name.lstrip('.')}.lock"
    held = acquire_mkdir_lock(lock_b, timeout=0.5)
    op_foreign = lock_b / foreign_name
    op_foreign.write_bytes(b"junk")

    with pytest.raises(OSError) as op_exc:
        release_mkdir_lock(lock_b, token=held.token)
    assert foreign_name in str(op_exc.value)
    assert not _owner_file(lock_b, held.token).exists()
    assert not _locktmp(lock_b).exists()
    op_foreign.unlink()
    lock_b.rmdir()

    # 3. Context manager normal exit retires owner file, marks released, and raises OSError.
    lock_c = tmp_path / f"ctx_{foreign_name.lstrip('.')}.lock"
    seen_lease: list[MkdirLock] = []
    with pytest.raises(OSError) as ctx_exc:
        with mkdir_lock(lock_c, timeout=0.5) as ctx_lease:
            seen_lease.append(ctx_lease)
            (lock_c / foreign_name).write_bytes(b"junk")
    assert foreign_name in str(ctx_exc.value)
    assert seen_lease[0].released is True
    assert not _owner_file(lock_c, seen_lease[0].token).exists()
    (lock_c / foreign_name).unlink()
    lock_c.rmdir()
    assert list(tmp_path.iterdir()) == []


def test_q5_release_handles_appledouble_sibling_entry(tmp_path: Path) -> None:
    """
    Review Q5: AppleDouble `._*` siblings never block retiring `owner-<token>.json`. On macOS,
    `rmdir()` removes orphaned `._*` entries automatically (self-healing to `True`); on other
    filesystems, release retires the owner record, marks the handle released, and raises `OSError`.
    """
    lock_path = tmp_path / "appledouble.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    ad_path = lock_path / "._owner"
    ad_path.write_bytes(b"appledouble")

    try:
        released = lease.release()
    except OSError as exc:
        assert "._owner" in str(exc)
        assert lease.released is True
        assert not _owner_file(lock_path, lease.token).exists()
        ad_path.unlink()
        lock_path.rmdir()
    else:
        assert released is True
        assert lease.released is True
        assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []


def test_q5_release_returns_true_when_successor_acquires_before_rmdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If `rmdir(<lock>)` hits ENOTEMPTY because a successor already acquired, release returns True."""
    lock_path = tmp_path / "q5_successor.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    real_rmdir = os.rmdir
    successor_tok = ml._new_lock_token()

    def rmdir_after_successor(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == lock_path and not any(lock_path.iterdir()):
            _write_owner_record(
                lock_path, _dead_owner_record(successor_tok, lock_name=lock_path.name)
            )
        real_rmdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "rmdir", rmdir_after_successor)
    assert lease.release() is True
    assert lease.released is True
    monkeypatch.setattr(os, "rmdir", real_rmdir)
    assert _owner_file(lock_path, successor_tok).is_file()
    assert release_mkdir_lock(lock_path, token=successor_tok) is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX chmod 0o555 semantics")
def test_q6_preexisting_unwritable_locktmp_falls_back_to_direct_unlink(tmp_path: Path) -> None:
    """
    Review Q6: If `.<name>.locktmp/` already exists and is unwritable (e.g. mode 0o555 or left
    non-empty by another UID), release must still fall back to token-safe direct unlink + rmdir.
    """
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        pytest.skip("chmod 0o555 does not deny root")

    lock_path = tmp_path / "q6_unwritable_lt.lock"
    locktmp = _locktmp(lock_path)
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    locktmp.mkdir(exist_ok=True)
    leftover = locktmp / "foreign-leftover"
    leftover.write_bytes(b"keep")
    locktmp.chmod(0o555)
    try:
        assert lease.release() is True
        assert lease.released is True
        assert not lock_path.exists()
    finally:
        locktmp.chmod(0o755)
        leftover.unlink(missing_ok=True)
        try:
            locktmp.rmdir()
        except OSError:
            pass


@pytest.mark.parametrize(
    "fail_errno",
    [
        e
        for e in (errno.ENOSPC, getattr(errno, "EDQUOT", None), errno.EACCES, errno.EPERM)
        if e is not None
    ],
)
def test_q6_full_filesystem_or_inaccessible_locktmp_falls_back_to_direct_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_errno: int
) -> None:
    """
    Review Q6: When creating `.<name>.locktmp/` fails with ENOSPC/EDQUOT/EACCES/EPERM during
    release (or dead-owner reclaim), release falls back to token-safe direct `os.unlink` + `rmdir`.
    """
    lock_path = tmp_path / f"q6_fallback_{fail_errno}.lock"
    locktmp = _locktmp(lock_path)
    real_mkdir = os.mkdir

    def fail_locktmp_mkdir(path: Any, mode: int = 0o777, *, dir_fd: int | None = None) -> None:
        if Path(path) == locktmp:
            raise OSError(fail_errno, os.strerror(fail_errno), str(path))
        real_mkdir(path, mode, dir_fd=dir_fd)

    monkeypatch.setattr(ml, "_WIN_RETRY_S", 0.03)

    # 1. MkdirLock.release() succeeds via direct unlink fallback.
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    monkeypatch.setattr("os.mkdir", fail_locktmp_mkdir)
    assert lease.release() is True
    assert lease.released is True
    assert not lock_path.exists()
    monkeypatch.setattr("os.mkdir", real_mkdir)

    # 2. Operator release_mkdir_lock(token=...) succeeds via direct unlink fallback.
    held = acquire_mkdir_lock(lock_path, timeout=0.5)
    monkeypatch.setattr("os.mkdir", fail_locktmp_mkdir)
    assert release_mkdir_lock(lock_path, token=held.token) is True
    assert not lock_path.exists()
    monkeypatch.setattr("os.mkdir", real_mkdir)

    # 3. Dead-owner reclaim succeeds via direct unlink fallback.
    dead_tok = ml._new_lock_token()
    _write_owner_record(lock_path, _dead_owner_record(dead_tok, lock_name=lock_path.name))
    insp = ml._inspect_lock_path(lock_path)
    monkeypatch.setattr("os.mkdir", fail_locktmp_mkdir)
    assert ml._reclaim_dead_lock(lock_path, insp, own_uid=insp.uid) == "reclaimed"
    assert not lock_path.exists()
    monkeypatch.setattr("os.mkdir", real_mkdir)

    # 4. Q5 + Q6 combined: foreign entry + inaccessible .locktmp still retires owner & raises OSError.
    lease2 = acquire_mkdir_lock(lock_path, timeout=0.5)
    (lock_path / ".DS_Store").write_bytes(b"junk")
    monkeypatch.setattr("os.mkdir", fail_locktmp_mkdir)
    with pytest.raises(OSError, match=r"\.DS_Store"):
        lease2.release()
    assert lease2.released is True
    assert not _owner_file(lock_path, lease2.token).exists()
    monkeypatch.setattr("os.mkdir", real_mkdir)
    (lock_path / ".DS_Store").unlink()
    lock_path.rmdir()
    assert list(tmp_path.iterdir()) == []


def test_q6_rename_enospc_into_existing_locktmp_falls_back_and_body_exception_gets_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Review Q6: ENOSPC on retire rename into a pre-existing `.locktmp/` falls back to direct
    unlink; if release still fails after a body exception, `__notes__` carries the token hint.
    """
    lock_path = tmp_path / "q6_rename_enospc.lock"
    locktmp = _locktmp(lock_path)
    real_rename = os.rename

    # 1. Pre-existing .locktmp + ENOSPC on retire rename -> falls back to direct unlink!
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    locktmp.mkdir(exist_ok=True)

    def enospc_on_retire(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst).name.startswith("retire-"):
            raise OSError(errno.ENOSPC, "No space left on device")
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", enospc_on_retire)
    assert lease.release() is True
    assert not lock_path.exists()
    assert not locktmp.exists()
    monkeypatch.setattr("os.rename", real_rename)

    # 2. Body exception + unrecoverable release failure -> body exception propagates with __notes__.
    seen_token = [""]

    def eio_on_retire(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst).name.startswith("retire-"):
            raise OSError(errno.EIO, "I/O failure during release")
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", eio_on_retire)
    with pytest.raises(ValueError, match="body failed") as exc_info:
        with mkdir_lock(lock_path, timeout=0.5) as held:
            seen_token[0] = held.token
            raise ValueError("body failed")
    monkeypatch.setattr("os.rename", real_rename)

    notes = getattr(exc_info.value, "__notes__", [])
    assert len(notes) == 1
    assert str(lock_path) in notes[0]
    assert seen_token[0] in notes[0]
    assert f"release_mkdir_lock({str(lock_path)!r}, token={seen_token[0]!r})" in notes[0]
    assert release_mkdir_lock(lock_path, token=seen_token[0]) is True
    assert list(tmp_path.iterdir()) == []


#
# ---- Review Q7, Q10, Q11 Regression Tests ----


def test_q7_release_succeeds_across_remount_or_changed_dev_ino(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Review Q7: `MkdirLock.release()` and `mkdir_lock()` exit must NOT fail with `LockLostError`
    when `(st_dev, st_ino)` of `<lock>` changes during the hold (automount/NFS remount,
    FAT/exFAT/SMB `noserverino`) while `owner-<token>.json` stays intact.
    """
    # 1. Split handle: replace directory inode underneath while keeping owner-<token>.json intact.
    lock_a = tmp_path / "remount_split.lock"
    lease = acquire_mkdir_lock(lock_a, timeout=0.5)
    orig_stat = os.lstat(lock_a)
    owner_bytes = _owner_file(lock_a, lease.token).read_bytes()

    recreated = tmp_path / "recreated_inode"
    recreated.mkdir()
    (recreated / f"{LOCK_OWNER_FILE_PREFIX}{lease.token}.json").write_bytes(owner_bytes)
    shutil.rmtree(lock_a)
    recreated.rename(lock_a)
    assert (os.lstat(lock_a).st_dev, os.lstat(lock_a).st_ino) != (
        orig_stat.st_dev,
        orig_stat.st_ino,
    )

    assert lease.release() is True
    assert lease.released is True
    assert not lock_a.exists()

    # 2. Context manager exit with mocked remounted st_dev/st_ino succeeds without LockLostError.
    lock_b = tmp_path / "remount_ctx.lock"
    real_lstat = os.lstat
    shift_dev_ino = [False]

    def shifted_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> Any:
        st = real_lstat(path) if dir_fd is None else real_lstat(path, dir_fd=dir_fd)
        if shift_dev_ino[0] and Path(path) == lock_b:
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_dev=st.st_dev + 99,
                st_ino=st.st_ino + 12345,
                st_mtime=st.st_mtime,
                st_ctime=st.st_ctime,
                st_size=st.st_size,
                st_uid=st.st_uid,
                st_gid=st.st_gid,
            )
        return st

    monkeypatch.setattr("os.lstat", shifted_lstat)
    with mkdir_lock(lock_b, timeout=0.5) as ctx_lease:
        shift_dev_ino[0] = True
    monkeypatch.setattr("os.lstat", real_lstat)
    assert ctx_lease.released is True
    assert not lock_b.exists()
    assert list(tmp_path.iterdir()) == []


def test_q10_mkdir_lock_public_surface_is_minimal(tmp_path: Path) -> None:
    """
    Review Q10: `MkdirLock` publicly exposes ONLY `lock_path`, `token`, `released`, and `release()`.
    `dev`, `ino`, and `pid` are not public fields or public constructor parameters.
    """
    public_fields = [f.name for f in dataclasses.fields(MkdirLock) if not f.name.startswith("_")]
    assert public_fields == ["lock_path", "token"]
    init_public_params = [
        name for name in inspect.signature(MkdirLock).parameters if not name.startswith("_")
    ]
    assert init_public_params == ["lock_path", "token"]

    lock_path = tmp_path / "q10.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:
        assert lease.lock_path == lock_path
        assert isinstance(lease.token, str) and ml._is_valid_token(lease.token)
        assert lease.released is False
        assert not hasattr(lease, "dev")
        assert not hasattr(lease, "ino")
        assert not hasattr(lease, "pid")
        assert "dev=" not in repr(lease) and "ino=" not in repr(lease) and "pid=" not in repr(lease)
    finally:
        assert lease.release() is True
    assert lease.released is True
    assert list(tmp_path.iterdir()) == []


def test_q11_lock_name_is_informational_on_read_and_renamed_lock_stays_valid(
    tmp_path: Path,
) -> None:
    """
    Review Q11: Writers still emit `lock_name` for human readability, but readers treat it as
    optional/informational. Renaming `<lock>` on disk (`a.lock` -> `b.lock`) or omitting
    `lock_name` still parses as valid (running if live, reclaimable if dead), never `"invalid"`.
    """
    # 1. Live lock directory renamed on disk: still valid & running, releasable by token.
    lock_a = tmp_path / "a.lock"
    lock_b = tmp_path / "b.lock"
    lease = acquire_mkdir_lock(lock_a, timeout=0.5)
    rec = json.loads(_owner_file(lock_a, lease.token).read_text(encoding="utf-8"))
    assert rec["lock_name"] == "a.lock"

    lock_a.rename(lock_b)
    insp_live = ml._inspect_lock_path(lock_b)
    assert insp_live.kind == "valid"
    assert insp_live.token == lease.token
    with pytest.raises(LockTimeoutError) as live_exc:
        acquire_mkdir_lock(lock_b, timeout=0.0)
    assert live_exc.value.holder_state == "running"
    assert live_exc.value.holder_token == lease.token
    assert release_mkdir_lock(lock_b, token=lease.token) is True
    assert not lock_b.exists()

    # 2. Dead lock directory renamed on disk: automatically reclaimed (not stuck "invalid").
    dead_a = tmp_path / "dead_a.lock"
    dead_b = tmp_path / "dead_b.lock"
    _write_owner_record(dead_a, _dead_owner_record(ml._new_lock_token(), lock_name="dead_a.lock"))
    dead_a.rename(dead_b)
    assert ml._inspect_lock_path(dead_b).kind == "valid"
    reclaimed = acquire_mkdir_lock(dead_b, timeout=0.0)
    assert reclaimed.release() is True

    # 3. Record omitting `lock_name` altogether is valid and reclaimable when dead.
    no_name_lock = tmp_path / "no_name.lock"
    no_name_tok = ml._new_lock_token()
    _write_owner_record(
        no_name_lock,
        {"format": LOCK_FORMAT_VERSION, "token": no_name_tok, "owner": _dead_owner_identity()},
    )
    assert ml._inspect_lock_path(no_name_lock).kind == "valid"
    reclaimed2 = acquire_mkdir_lock(no_name_lock, timeout=0.0)
    assert reclaimed2.release() is True
    assert list(tmp_path.iterdir()) == []


def test_q12_failed_empty_dir_rmdir_sleeps_instead_of_spinning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Review Q12: When an empty `<lock>` directory cannot be replaced by rename nor removed by
    `rmdir` (e.g. `EBUSY` mount point or Windows open handle), the contention loop sleeps with
    jitter rather than spinning at 100% CPU.
    """
    lock_path = tmp_path / "busy_empty.lock"
    lock_path.mkdir()

    real_rename = os.rename
    real_rmdir = os.rmdir
    rename_attempts = [0]
    rmdir_attempts = [0]

    def eexist_on_empty_lock(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst) == lock_path:
            rename_attempts[0] += 1
            raise OSError(errno.ENOTEMPTY, "simulated unreplaceable empty mount point", str(dst))
        if src_dir_fd is None and dst_dir_fd is None:
            real_rename(src, dst)
        else:
            real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def ebusy_on_empty_lock(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> None:
        if Path(path) == lock_path:
            rmdir_attempts[0] += 1
            raise OSError(errno.EBUSY, "Device or resource busy", str(path))
        if dir_fd is None:
            real_rmdir(path)
        else:
            real_rmdir(path, dir_fd=dir_fd)

    monkeypatch.setattr("os.rename", eexist_on_empty_lock)
    monkeypatch.setattr("os.rmdir", ebusy_on_empty_lock)

    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.08, poll_interval=0.02)
    assert exc_info.value.holder_state == "contended"
    # With poll_interval=0.02 (jitter 0.01-0.03s) over 0.08s, attempts stay small (~3-10), never spinning.
    assert 1 <= rename_attempts[0] <= 15
    assert 1 <= rmdir_attempts[0] <= 15

    # When rmdir succeeds on an empty `<lock>`, immediate retry still succeeds even at timeout=0.0.
    monkeypatch.setattr("os.rmdir", real_rmdir)
    monkeypatch.setattr("os.rename", real_rename)
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("err_no", "err_msg"),
    [
        (errno.EMFILE, "Too many open files"),
        (errno.EIO, "Input/output error"),
    ],
)
def test_q13_inspection_io_error_reports_unknown_not_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err_no: int, err_msg: str
) -> None:
    """
    Review Q13: Operational `OSError`s (`EMFILE`, `EIO`, etc.) during lock inspection produce
    `kind="io_error"` and `LockTimeoutError(holder_state="unknown")`, never `holder_state="invalid"`
    with advice to delete a live lock.
    """
    lock_path = tmp_path / f"io_err_{err_no}.lock"
    holder = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:
        owner_file = _owner_file(lock_path, holder.token)
        real_read = ml._read_regular_file
        real_listdir = os.listdir

        def fail_read(
            path: Path, max_bytes: int = ml._MAX_OWNER_BYTES
        ) -> tuple[Literal["ok", "invalid", "oversized"], bytes | None]:
            if path == owner_file:
                raise OSError(err_no, err_msg, str(path))
            return real_read(path, max_bytes)

        monkeypatch.setattr(ml, "_read_regular_file", fail_read)
        insp_read = ml._inspect_lock_path(lock_path)
        assert insp_read.kind == "io_error"
        assert err_msg in insp_read.detail
        with pytest.raises(LockTimeoutError) as exc_read:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert exc_read.value.holder_state == "unknown"
        assert exc_read.value.holder_token is None
        msg_read = str(exc_read.value)
        assert err_msg in msg_read
        assert "not a valid" not in msg_read
        assert "stop every process" not in msg_read

        monkeypatch.setattr(ml, "_read_regular_file", real_read)

        def fail_listdir(path: Any = ".") -> list[str]:
            if not isinstance(path, int) and Path(path) == lock_path:
                raise OSError(err_no, err_msg, str(path))
            return real_listdir(path)

        monkeypatch.setattr("os.listdir", fail_listdir)
        insp_dir = ml._inspect_lock_path(lock_path)
        assert insp_dir.kind == "io_error"
        with pytest.raises(LockTimeoutError) as exc_dir:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert exc_dir.value.holder_state == "unknown"
        assert exc_dir.value.holder_token is None
        assert err_msg in str(exc_dir.value)
        assert "not a valid" not in str(exc_dir.value)
        monkeypatch.setattr("os.listdir", real_listdir)
    finally:
        assert holder.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("err_no", [errno.EEXIST, errno.ENOTEMPTY])
def test_q14_lost_reply_eexist_or_enotempty_completes_own_handoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    err_no: int,
) -> None:
    """
    Review Q14: If publish `os.rename(stage, lock_path)` actually committed on disk but raised
    `EEXIST` or `ENOTEMPTY`, `_handle_contention` detects our own token and completes the
    handoff even at `timeout=0.0` instead of timing out and stranding our lock.
    """
    lock_path = tmp_path / "lost_reply_eexist.lock"
    real_rename = os.rename
    injected = [False]

    def commit_then_raise(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if src_dir_fd is None and dst_dir_fd is None:
            real_rename(src, dst)
        else:
            real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
        if Path(dst) == lock_path and not injected[0]:
            injected[0] = True
            if err_no == errno.EEXIST:
                raise FileExistsError(errno.EEXIST, "File exists", str(dst))
            raise OSError(errno.ENOTEMPTY, "Directory not empty", str(dst))

    monkeypatch.setattr("os.rename", commit_then_raise)
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        assert injected == [True]
        assert _owner_file(lock_path, lease.token).is_file()
    finally:
        monkeypatch.setattr("os.rename", real_rename)
        assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


def test_q15_prune_throttled_per_interval_skipped_on_timeout_zero_and_avoids_hol_starvation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Review Q15:
    1. `timeout == 0` skips sidecar pruning completely.
    2. `timeout > 0` throttles pruning to at most once per `retention_s / 4` per path/process.
    3. Streaming `os.scandir()` advances past >64 unprunable expired entries without starving
       later prunable expired entries.
    """
    lock_path = tmp_path / "throttled.lock"
    prune_calls = [0]
    real_prune = ml._prune_expired_sidecars

    def spy_prune(
        path: Path,
        retention_s: float,
        *,
        now_s: float | None = None,
        exclude_names: frozenset[str] = ml._EMPTY_NAMES,
        max_entries: int | None = ml._MAX_PRUNE_CANDIDATES_PER_ACQUIRE,
    ) -> bool:
        prune_calls[0] += 1
        return real_prune(
            path,
            retention_s,
            now_s=now_s,
            exclude_names=exclude_names,
            max_entries=max_entries,
        )

    monkeypatch.setattr(ml, "_prune_expired_sidecars", spy_prune)

    # 1. `timeout == 0` never invokes pruning.
    lease0 = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease0.release() is True
    assert prune_calls == [0]

    # 2. `timeout > 0` prunes once, throttles within `retention_s / 4`, then prunes again after.
    fake_mono = [1000.0]
    monkeypatch.setattr(ml.time, "monotonic", lambda: fake_mono[0])

    lease1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    assert lease1.release() is True
    assert prune_calls == [1]

    fake_mono[0] += 10.0  # well inside 300.5 / 4 (~75.1s)
    lease2 = acquire_mkdir_lock(lock_path, timeout=0.5)
    assert lease2.release() is True
    assert prune_calls == [1]

    fake_mono[0] += 100.0  # past retention_s / 4
    lease3 = acquire_mkdir_lock(lock_path, timeout=0.5)
    assert lease3.release() is True
    assert prune_calls == [2]

    # 3. Unprunable expired entries (>64) at head of `.locktmp/` never starve valid expired entries.
    monkeypatch.undo()
    hol_lock = tmp_path / "hol.lock"
    locktmp = _locktmp(hol_lock)
    locktmp.mkdir()
    unprunable_count = ml._MAX_PRUNE_CANDIDATES_PER_ACQUIRE + 6
    prunable_count = 10
    for i in range(unprunable_count):
        tok = f"20260101T000000Z-{i:06d}-holbad{i:03d}"
        stage = locktmp / f"stage-{tok}"
        stage.mkdir()
        # Foreign file inside stage-* makes `_prune_verified_sidecar_dir()` refuse to delete it.
        (stage / "foreign-keep.txt").write_text("keep", encoding="utf-8")
    for i in range(prunable_count):
        tok = f"20260101T000000Z-{i:06d}-holok{i:03d}"
        stage = locktmp / f"stage-{tok}"
        stage.mkdir()
        (stage / f"{LOCK_OWNER_FILE_PREFIX}{tok}.json").write_bytes(b"")

    assert ml._prune_expired_sidecars(hol_lock, 300.0, now_s=time.time() + 1000.0) is True
    remaining_names = sorted(p.name for p in locktmp.iterdir())
    assert len(remaining_names) == unprunable_count
    assert all("holbad" in n for n in remaining_names)


def test_q16_process_identity_cached_per_fork_generation_and_ticks_skip_btime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Review Q16:
    1. Constant per-process identity is cached per `(_fork_generation, os.getpid())` across
       acquisitions and liveness polls, and invalidated on `_after_fork_in_child()`.
    2. On Linux, comparing `start_ticks` in `_pid_identity()` never reads `/proc/stat` `btime`.
    """
    # 1. Verify identity cache reuse and fork invalidation.
    ml._clear_identity_cache()
    assert ml._self_identity_cache is None
    rec1 = ml._build_owner_identity()
    snap1 = ml._self_identity_cache
    assert snap1 is not None
    rec2 = ml._build_owner_identity()
    assert rec1 == rec2
    assert ml._self_identity_cache is snap1
    # Probing owner liveness reuses the exact same cached identity object.
    assert ml._probe_owner_liveness(rec1) is True
    assert ml._self_identity_cache is snap1
    # Simulated fork clears cache and rotates fork generation so the child recomputes.
    ml._after_fork_in_child()
    assert ml._self_identity_cache is None
    rec3 = ml._build_owner_identity()
    snap3 = ml._self_identity_cache
    assert snap3 is not None and snap3 is not snap1
    assert rec3["pid"] == os.getpid()

    # 2. On Linux, `start_ticks` comparison never reads `/proc/stat` `btime`.
    btime_calls = [0]
    real_read_text = Path.read_text

    def fake_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        s = self.as_posix()
        if s == "/proc/4242/stat":
            return "4242 (worker) S " + " ".join(["0"] * 18) + " 500 0 0"
        if s == "/proc/stat":
            btime_calls[0] += 1
            return "cpu 0 0 0 0\nbtime 1700000000\n"
        return real_read_text(self, *args, **kwargs)

    def _fake_sysconf(_name: str | int) -> int:
        return 100

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ml, "_procfs_is_own_pidns", lambda: True)
    monkeypatch.setattr(Path, "read_text", fake_read_text)
    monkeypatch.setattr(os, "sysconf", _fake_sysconf, raising=False)

    assert (
        ml._pid_identity(4242, expected_create_time=1700000005.0, expected_start_ticks=500)
        == "verified"
    )
    assert (
        ml._pid_identity(4242, expected_create_time=1700000004.0, expected_start_ticks=499)
        == "dead"
    )
    assert (
        ml._pid_identity(4242, expected_create_time=1700000010.0, expected_start_ticks=999) is None
    )
    assert btime_calls == [0]

    # Only when `expected_start_ticks` is absent and `expected_create_time` is provided do we read `btime`.
    assert (
        ml._pid_identity(4242, expected_create_time=1700000005.0, expected_start_ticks=None)
        == "verified"
    )
    assert btime_calls == [1]


def test_nfs_negative_dentry_revalidation_in_ensure_locktmp_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    On default-caching Linux NFS, `os.mkdir(locktmp)` can get `FileExistsError` from the server
    while `os.lstat(locktmp)` hits a stale negative dentry (`FileNotFoundError`). Verify
    `_ensure_locktmp_dir()` forces parent revalidation (`os.listdir(parent)`) and recovers.
    """
    lock_path = tmp_path / "nfs_neg.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()

    revalidations: list[Path] = []
    real_lstat = os.lstat
    real_revalidate = ml._revalidate_parent_dir
    stale_hits = [0]

    def fake_lstat(p: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(p) == locktmp and stale_hits[0] < 2:
            stale_hits[0] += 1
            raise FileNotFoundError(errno.ENOENT, "stale negative dentry", str(p))
        return real_lstat(p, *args, **kwargs)

    def track_revalidate(parent: Path) -> None:
        revalidations.append(parent)
        real_revalidate(parent)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    monkeypatch.setattr(ml, "_revalidate_parent_dir", track_revalidate)

    assert ml._ensure_locktmp_dir(lock_path) == locktmp
    assert stale_hits == [2]
    assert revalidations == [tmp_path, tmp_path]


def test_linux_smb_transient_eio_retried_only_on_smb_mounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Linux `cifs_rename2` maps transient SMB2 `STATUS_SHARING_VIOLATION` / `STATUS_DELETE_PENDING`
    collisions to `EIO`. Verify `_retire_lock()` retries transient `EIO` on SMB mounts while
    still propagating `EIO` immediately on local filesystems.
    """
    lock_path = tmp_path / "smb_eio.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    real_rename = os.rename
    eio_hits = [0]

    def fail_retire_eio_twice(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if (
            Path(src).parent == lock_path
            and Path(dst).name.startswith("retire-")
            and eio_hits[0] < 2
        ):
            eio_hits[0] += 1
            raise OSError(errno.EIO, "Input/output error")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", fail_retire_eio_twice)

    def _smb_mount(_p: Path) -> bool:
        return True

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _smb_mount)

    assert lease.release() is True
    assert eio_hits == [2]
    assert not lock_path.exists()

    # Persistent EIO (a handle that the server never gives up): release raises and can be
    # retried. It must not unlink the record in place, which could block `<lock>` for good.
    persistent_lock = tmp_path / "smb_persistent_eio.lock"
    persistent_lease = acquire_mkdir_lock(persistent_lock, timeout=0.5)
    persistent_hits = [0]

    def fail_retire_eio_always(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(src).parent == persistent_lock and Path(dst).name.startswith("retire-"):
            persistent_hits[0] += 1
            raise OSError(errno.EIO, "Input/output error")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", fail_retire_eio_always)
    with monkeypatch.context() as m:
        m.setattr(ml, "_SMB_LEAKED_HANDLE_WAIT_S", 1.0)
        with pytest.raises(OSError) as persistent_exc:
            persistent_lease.release()
    assert persistent_exc.value.errno == errno.EIO
    assert persistent_hits[0] > 1
    assert (persistent_lock / f"owner-{persistent_lease.token}.json").exists()
    monkeypatch.setattr("os.rename", real_rename)
    assert persistent_lease.release() is True
    assert not persistent_lock.exists()
    assert not _locktmp(persistent_lock).exists()

    # On non-SMB mounts, EIO must still propagate immediately without retrying.
    local_lock = tmp_path / "local_eio.lock"
    local_lease = acquire_mkdir_lock(local_lock, timeout=0.5)
    local_hits = [0]

    def fail_local_eio(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(src).parent == local_lock and Path(dst).name.startswith("retire-"):
            local_hits[0] += 1
            raise OSError(errno.EIO, "Input/output error")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", fail_local_eio)

    def _non_smb_mount(_p: Path) -> bool:
        return False

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _non_smb_mount)
    with pytest.raises(OSError) as exc_info:
        local_lease.release()
    assert exc_info.value.errno == errno.EIO
    assert local_hits == [1]
    monkeypatch.setattr("os.rename", real_rename)
    assert release_mkdir_lock(local_lock, token=local_lease.token) is True


def test_smb_synthetic_inode_change_silly_rename_and_enotdir_resilience(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Live Linux CIFS/SMB 3.0 regressions:
    1. Mid-inspection synthetic `st_ino` change (`cifs_autodisable_serverino` / `noserverino`)
       must not cause `_inspect_lock_path` to return `"absent"` or `release()` to raise
       `LockLostError`.
    2. Ephemeral Linux CIFS/SMB silly-rename files (`.__smb*`) inside `<lock>/` must not
       trigger `_ForeignEntriesLeftoverError` on release or `"unexpected"` on inspection.
    3. Transient `NotADirectoryError` (`ENOTDIR`) on Linux SMB `os.rename(stage, lock)` when
       `<lock>` is a real directory or absent retries as contention while real regular files
       still raise `NotADirectoryError`.
    """
    # 1. Mid-inspection st_ino change (like CIFS autodisabling serverino between lstat calls).
    lock_ino = tmp_path / "ino_shift.lock"
    real_lstat = os.lstat
    lstat_calls = [0]

    with mkdir_lock(lock_ino, timeout=1.0) as lease:

        def shifting_lstat(
            p: os.PathLike[str] | str, *, dir_fd: int | None = None
        ) -> os.stat_result:
            st = real_lstat(p, dir_fd=dir_fd)
            if Path(p) == lock_ino:
                lstat_calls[0] += 1
                vals = list(st)
                vals[1] = st.st_ino + lstat_calls[0] * 1000
                extra: dict[str, Any] = {}
                for attr in ("st_file_attributes", "st_reparse_tag"):
                    if hasattr(st, attr):
                        extra[attr] = getattr(st, attr)
                return os.stat_result(vals, extra) if extra else os.stat_result(vals)
            return st

        monkeypatch.setattr("os.lstat", shifting_lstat)
        insp = ml._inspect_lock_path(lock_ino, raise_on_error=True, target_token=lease.token)
        assert insp.kind == "valid"
        assert insp.token == lease.token
        # Context exit release() must succeed cleanly without LockLostError.
    monkeypatch.setattr("os.lstat", real_lstat)
    assert not lock_ino.exists()

    # 2. Ephemeral Linux CIFS/SMB `.__smb*` silly-rename placeholders.
    def _smb_mount(_p: Path) -> bool:
        return True

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _smb_mount)
    silly_only_dir = tmp_path / "silly_only.lock"
    silly_only_dir.mkdir()
    (silly_only_dir / ".__smb0006").write_bytes(b"placeholder")
    assert ml._inspect_lock_path(silly_only_dir).kind == "empty"
    (silly_only_dir / ".__smb0006").unlink()
    silly_only_dir.rmdir()

    lock_silly = tmp_path / "silly.lock"
    lease_silly = acquire_mkdir_lock(lock_silly, timeout=1.0)
    silly_file = lock_silly / ".__smb0006"
    silly_file.write_bytes(b"placeholder")
    # Inspection ignores `.__smb0006` alongside valid owner file on Linux SMB.
    insp_silly = ml._inspect_lock_path(lock_silly)
    assert insp_silly.kind == "valid"
    assert insp_silly.token == lease_silly.token
    # Release retires `owner-<token>.json` without raising _ForeignEntriesLeftoverError.
    assert lease_silly.release() is True
    assert not (lock_silly / f"owner-{lease_silly.token}.json").exists()
    if lock_silly.exists():
        # Note: macOS APFS rmdir auto-deletes `._*` AppleDouble entries; Linux leaves them.
        assert ml._inspect_lock_path(lock_silly).kind == "empty"
        silly_file.unlink()
        lock_silly.rmdir()

    # 3. Transient Linux SMB ENOTDIR on os.rename(stage, lock) when lock is absent/directory.
    lock_enotdir = tmp_path / "smb_enotdir.lock"
    real_rename = os.rename
    enotdir_hits = [0]

    def fail_enotdir_once(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst) == lock_enotdir and enotdir_hits[0] == 0:
            enotdir_hits[0] += 1
            raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(src), None, str(dst))
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.rename", fail_enotdir_once)
    with mkdir_lock(lock_enotdir, timeout=1.0):
        assert enotdir_hits == [1]

    # A real regular file at the lock path on SMB still raises NotADirectoryError after a recheck.
    monkeypatch.setattr(ml, "_SMB_NOT_A_DIR_RECHECK_S", 0.2)
    monkeypatch.setattr("os.rename", real_rename)
    reg_file = tmp_path / "real_file.lock"
    reg_file.write_text("not a dir", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(reg_file, timeout=1.0)

    # 4. Linux SMB lost-reply EIO on the full-disk direct unlink (server deleted file, then EIO)
    # must reconcile as released (True), not spurious LockLostError (False).
    lock_unlink_eio = tmp_path / "smb_unlink_eio.lock"
    real_unlink = os.unlink
    unlink_eio_hits = [0]

    def fail_rename_enospc(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(src).parent == lock_unlink_eio and Path(dst).name.startswith("retire-"):
            raise OSError(errno.ENOSPC, "No space left on device")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def unlink_succeeds_then_raises_eio(
        p: os.PathLike[str] | str, *, dir_fd: int | None = None
    ) -> None:
        if Path(p).parent == lock_unlink_eio and unlink_eio_hits[0] == 0:
            unlink_eio_hits[0] += 1
            real_unlink(p, dir_fd=dir_fd)
            raise OSError(errno.EIO, "Input/output error")
        real_unlink(p, dir_fd=dir_fd)

    with mkdir_lock(lock_unlink_eio, timeout=1.0):
        monkeypatch.setattr("os.rename", fail_rename_enospc)
        monkeypatch.setattr("os.unlink", unlink_succeeds_then_raises_eio)
    assert unlink_eio_hits == [1]
    assert not lock_unlink_eio.exists()


def test_nfs4_estale_on_locktmp_purges_dentry_and_falls_back_on_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Live Linux NFSv4.2 regression:
    1. When `os.mkdir(.locktmp)` hits `FileExistsError` and `os.lstat(.locktmp)` returns
       `ESTALE` (stale positive NFSv4 dentry), `_ensure_locktmp_dir` calls `os.rmdir(.locktmp)`
       to force wire revalidation and recover cleanly.
    2. If `.locktmp` persistently raises `ESTALE` during `release()`, `_retire_lock` falls back
       to token-safe direct unlink rather than stranding the held lock.
    """
    lock_path = tmp_path / "estale.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    real_lstat = os.lstat
    real_rmdir = os.rmdir
    estale_cleared = [False]

    def lstat_stale_until_rmdir(
        p: os.PathLike[str] | str, *, dir_fd: int | None = None
    ) -> os.stat_result:
        if Path(p) == locktmp and not estale_cleared[0]:
            raise OSError(errno.ESTALE, "Stale file handle", str(p))
        return real_lstat(p, dir_fd=dir_fd)

    def rmdir_clears_stale(p: os.PathLike[str] | str, *, dir_fd: int | None = None) -> None:
        if Path(p) == locktmp:
            estale_cleared[0] = True
        real_rmdir(p, dir_fd=dir_fd)

    monkeypatch.setattr("os.lstat", lstat_stale_until_rmdir)
    monkeypatch.setattr("os.rmdir", rmdir_clears_stale)
    assert ml._ensure_locktmp_dir(lock_path) == locktmp
    assert estale_cleared == [True]
    monkeypatch.setattr("os.lstat", real_lstat)
    monkeypatch.setattr("os.rmdir", real_rmdir)
    locktmp.rmdir()

    # Persistent ESTALE from `_ensure_locktmp_dir` during release falls back to direct unlink.
    lease = acquire_mkdir_lock(lock_path, timeout=1.0)

    def always_estale(_p: Path) -> Path:
        raise OSError(errno.ESTALE, "Stale file handle", str(_locktmp(_p)))

    monkeypatch.setattr(ml, "_ensure_locktmp_dir", always_estale)
    assert lease.release() is True
    assert not lock_path.exists()


def test_linux_smb_transient_non_directory_lstat_is_rechecked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Live Linux SMB 3.0 `SIGKILL` stress regression: a contended `os.rename(stage, lock)` raised
    `ENOTDIR` and the follow-up inspection briefly saw a non-directory at `<lock>`, so `acquire`
    raised `NotADirectoryError` although no regular file ever existed there. A non-directory
    reading on SMB must persist across rechecks before acquire trusts it; a real regular file
    still raises, and other filesystems still fail on the first reading.
    """
    lock_path = tmp_path / "smb_non_dir.lock"
    reg_file = tmp_path / "regular"
    reg_file.write_text("x", encoding="utf-8")
    real_lstat = os.lstat
    real_rename = os.rename
    stale_reads = [0]
    enotdir_hits = [0]
    on_smb = [True]

    def _smb_mount(_p: Path) -> bool:
        return on_smb[0]

    def stale_lstat(p: os.PathLike[str] | str, *, dir_fd: int | None = None) -> os.stat_result:
        if Path(p) == lock_path and stale_reads[0] > 0:
            stale_reads[0] -= 1
            return real_lstat(reg_file)
        return real_lstat(p, dir_fd=dir_fd)

    def fail_enotdir_once(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst) == lock_path and enotdir_hits[0] == 0:
            enotdir_hits[0] += 1
            stale_reads[0] = 2
            raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(src), None, str(dst))
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _smb_mount)
    monkeypatch.setattr("os.lstat", stale_lstat)
    monkeypatch.setattr("os.rename", fail_enotdir_once)
    with mkdir_lock(lock_path, timeout=5.0):
        assert enotdir_hits == [1]
        assert stale_reads == [0]
    assert not lock_path.exists()

    # A real regular file on SMB is still refused.
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(reg_file, timeout=5.0)

    # Off SMB, the first ENOTDIR is authoritative.
    on_smb[0] = False
    enotdir_hits[0] = 0
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(lock_path, timeout=5.0)
    assert enotdir_hits == [1]


def _always_true(_path: Path) -> bool:
    return True


def _never_local(_path: Path) -> bool:
    return False


def test_refresh_does_not_list_or_touch_a_local_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only network drives show stale entries. Listing a large local directory is slow."""
    calls: list[str] = []

    def record(name: str) -> Callable[..., list[str]]:
        def call(*_args: Any, **_kwargs: Any) -> list[str]:
            calls.append(name)
            return []

        return call

    monkeypatch.setattr("os.listdir", record("listdir"))
    monkeypatch.setattr("os.utime", record("utime"))
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _always_true)
    ml._revalidate_parent_dir(tmp_path)
    ml._drop_stale_dir_cache(tmp_path, tmp_path / "child")
    assert calls == []
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _never_local)
    ml._revalidate_parent_dir(tmp_path)
    assert "listdir" in calls


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux mountinfo")
def test_mountinfo_carriage_return_cannot_forge_a_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kernel does not escape `\\r` in mount paths, so it must not start a new line."""
    forged = b"7 1 0:7 /evil\r42 1 0:9 / /x rw - ext4 forged rw\n"
    real = b"42 1 0:9 / /mnt rw,relatime shared:1 - 9p host rw\n"
    real_read_bytes = Path.read_bytes

    def fake_read_bytes(self: Path) -> bytes:
        if str(self) == "/proc/self/mountinfo":
            return forged + real
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fake_read_bytes)

    def fake_mount_id(_path: Path) -> str:
        return "42"

    monkeypatch.setattr(ml, "_linux_mount_id", fake_mount_id)
    assert ml._linux_mount_fstype(tmp_path) == "9p"


@pytest.mark.parametrize("refusal", [errno.ENOTDIR, errno.ENOTEMPTY])
def test_linux_smb_acquire_waits_out_a_cached_non_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusal: int
) -> None:
    """
    An SMB client can cache a wrong file type for `<lock>` for a second. `acquire` must not
    raise `NotADirectoryError` for it, but must for a real regular file. If the timeout ends
    before the two can be told apart, it is a timeout.
    """
    lock_path = tmp_path / "cached.lock"
    reg_file = tmp_path / "regular"
    reg_file.write_text("x", encoding="utf-8")
    real_lstat = os.lstat
    real_rename = os.rename
    stale_until = [0.0]
    stale_for = [0.3]

    def stale_lstat(p: Any, *, dir_fd: int | None = None) -> os.stat_result:
        if Path(p) == lock_path and time.monotonic() < stale_until[0]:
            return real_lstat(reg_file)
        return real_lstat(p, dir_fd=dir_fd)

    def refuse_once(src: Any, dst: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_path and stale_until[0] == 0.0:
            stale_until[0] = time.monotonic() + stale_for[0]
            raise OSError(refusal, os.strerror(refusal), str(src), None, str(dst))
        real_rename(src, dst, **kwargs)

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr("os.lstat", stale_lstat)
    monkeypatch.setattr("os.rename", refuse_once)
    with mkdir_lock(lock_path, timeout=5.0):
        assert time.monotonic() >= stale_until[0] > 0.0

    stale_for[0] = 60.0
    for timeout in (0.0, 0.2):
        stale_until[0] = 0.0
        began = time.monotonic()
        with pytest.raises(LockTimeoutError, match="SMB mount can say so wrongly") as caught:
            acquire_mkdir_lock(lock_path, timeout=timeout)
        assert caught.value.holder_state == "unknown"
        assert time.monotonic() - began < timeout + 1.0, "the recheck ignored the timeout"
        assert not getattr(caught.value, "__notes__", [])
    stale_until[0], stale_for[0] = 0.0, 0.3
    assert acquire_mkdir_lock(lock_path, timeout=5.0).release() is True

    monkeypatch.setattr(ml, "_SMB_NOT_A_DIR_RECHECK_S", 0.2)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(reg_file, timeout=5.0)
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(link, timeout=0.0)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows handles a refused rename itself")
@pytest.mark.parametrize("lasting", [False, True])
def test_linux_smb_acquire_waits_out_a_refused_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lasting: bool
) -> None:
    """
    Samba refuses the publishing rename while another process has the previous `<lock>` open.
    Only a lasting refusal is a permission problem.
    """
    lock_path = tmp_path / "refused.lock"
    real_rename = os.rename
    refused = [0]

    def rename(src: Any, dst: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_path and (lasting or refused[0] < 6):
            refused[0] += 1
            raise PermissionError(errno.EACCES, "Permission denied", str(src), None, str(dst))
        real_rename(src, dst, **kwargs)

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr(ml, "_SMB_DENIED_GRACE_S", 0.3 if lasting else 30.0)
    monkeypatch.setattr("os.rename", rename)
    if lasting:
        with pytest.raises(PermissionError, match="cannot publish lock"):
            acquire_mkdir_lock(lock_path, timeout=10, poll_interval=0.01)
    else:
        with mkdir_lock(lock_path, timeout=10, poll_interval=0.01):
            assert refused == [6]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX errno injection")
def test_a_wrong_loss_at_the_end_of_a_with_block_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "x.lock"
    real_lstat = os.lstat
    held: list[MkdirLock] = []

    def absent(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == lock_path:
            raise FileNotFoundError(errno.ENOENT, "No such file", str(path))
        return real_lstat(path, *args, **kwargs)

    with pytest.raises(ml.LockLostError):
        with mkdir_lock(lock_path) as handle:
            held.append(handle)
            monkeypatch.setattr(os, "lstat", absent)
    monkeypatch.setattr(os, "lstat", real_lstat)
    assert lock_path.exists()
    assert held[0].release() is True
    assert not lock_path.exists()


def test_linux_smb_release_outlasts_a_leaked_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A handle leaked by a killed waiter blocks the release rename until the server gives up on
    it. Release must wait longer than its usual limit, and never unlink the record in place.
    """
    lock_path = tmp_path / "leaked.lock"
    handle = acquire_mkdir_lock(lock_path, timeout=5.0)
    owner_path = lock_path / f"owner-{handle.token}.json"
    real_rename, real_unlink = os.rename, os.unlink
    freed_at = time.monotonic() + 0.4
    refused = [0]

    def refused_until_freed(src: Any, dst: Any, **kwargs: Any) -> None:
        if Path(src) == owner_path and time.monotonic() < freed_at:
            refused[0] += 1
            raise OSError(errno.EIO, "Input/output error", str(src), None, str(dst))
        real_rename(src, dst, **kwargs)

    def no_unlink_in_place(target: Any, **kwargs: Any) -> None:
        assert Path(target) != owner_path
        real_unlink(target, **kwargs)

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr(ml, "_WIN_RETRY_S", 0.05)
    monkeypatch.setattr("os.rename", refused_until_freed)
    monkeypatch.setattr("os.unlink", no_unlink_in_place)
    assert handle.release() is True
    assert refused[0] > 1
    assert not lock_path.exists()


@pytest.mark.parametrize(("on_smb", "expected_reads"), [(True, 1), (False, None)])
def test_linux_smb_waiter_reads_each_record_once_after_a_delay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on_smb: bool, expected_reads: int | None
) -> None:
    """Each open of a record by a waiter can leak a server handle if the waiter is killed."""
    lock_path = tmp_path / "busy.lock"
    real_read = ml._read_regular_file
    read_times: list[float] = []

    def record_read(path: Path, max_bytes: int = ml._MAX_OWNER_BYTES) -> Any:
        if path.parent == lock_path:
            read_times.append(time.monotonic())
        return real_read(path, max_bytes)

    def is_smb(_path: Path) -> bool:
        return on_smb

    with mkdir_lock(lock_path) as held:
        monkeypatch.setattr(ml, "_is_linux_smb_filesystem", is_smb)
        monkeypatch.setattr(ml, "_SMB_READ_DELAY_S", 0.2)
        monkeypatch.setattr(ml, "_read_regular_file", record_read)
        began = time.monotonic()
        with pytest.raises(LockTimeoutError) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.5, poll_interval=0.02)
        # The error still names the holder.
        assert exc_info.value.holder_token == held.token
        if expected_reads is None:
            assert len(read_times) > 5
        else:
            assert len(read_times) == expected_reads
            assert read_times[0] - began >= 0.2


def _leave_dead_lock(lock_path: Path) -> None:
    code = f"import os, strif; strif.acquire_mkdir_lock({str(lock_path)!r}); os._exit(0)"
    subprocess.run([sys.executable, "-c", code], check=True)


def _count_record_reads(monkeypatch: pytest.MonkeyPatch, lock_path: Path) -> list[str]:
    """Record the names of the files that are opened for reading inside `lock_path`."""
    real_read = ml._read_regular_file
    names: list[str] = []

    def record_read(path: Path, max_bytes: int = ml._MAX_OWNER_BYTES) -> Any:
        if path.parent == lock_path:
            names.append(path.name)
        return real_read(path, max_bytes)

    monkeypatch.setattr(ml, "_read_regular_file", record_read)
    return names


@pytest.mark.parametrize("timeout", [0.0, 0.2])
def test_linux_smb_short_timeout_recovers_a_dead_lock_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timeout: float
) -> None:
    """The read delay must not apply to short timeouts, or they could not recover a lock."""
    lock_path = tmp_path / "dead.lock"
    _leave_dead_lock(lock_path)
    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr(ml, "_SMB_READ_DELAY_S", 30.0)
    began = time.monotonic()
    with mkdir_lock(lock_path, timeout=timeout):
        assert time.monotonic() - began < 5.0


def test_linux_smb_read_delay_ends_at_the_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A holder first seen just before the deadline is still read, without a longer wait."""
    lock_path = tmp_path / "late.lock"
    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr(ml, "_SMB_READ_DELAY_S", 0.9)
    first = acquire_mkdir_lock(lock_path)
    (tmp_path / "other").mkdir()
    second = acquire_mkdir_lock(tmp_path / "other" / lock_path.name)
    first_name, second_name = (f"owner-{handle.token}.json" for handle in (first, second))

    def swap_holder() -> None:
        # Swap the records without leaving the lock free in between.
        time.sleep(0.6)
        os.rename(second.lock_path / second_name, lock_path / second_name)
        os.rename(lock_path / first_name, tmp_path / first_name)

    thread = threading.Thread(target=swap_holder)
    thread.start()
    began = time.monotonic()
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=1.0, poll_interval=0.05)
    elapsed = time.monotonic() - began
    thread.join()
    assert exc_info.value.holder_token == second.token
    assert elapsed < 1.4


@pytest.mark.skipif(sys.platform == "win32", reason="Linux-only code: needs a no-follow utime")
@pytest.mark.parametrize("record_is_gone", [False, True])
def test_linux_smb_release_survives_missing_file_errors_between_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, record_is_gone: bool
) -> None:
    """
    Missing-file errors must not end a release early while the lock is still held. If the
    record is really gone and only the listing is stale, release reports the loss at once.
    """
    lock_path = tmp_path / "vanish.lock"
    handle = acquire_mkdir_lock(lock_path)
    owner_path = lock_path / f"owner-{handle.token}.json"
    real_rename, real_listdir, real_unlink = os.rename, os.listdir, os.unlink
    tries = [0]

    def failing_rename(src: Any, dst: Any, **kwargs: Any) -> None:
        if Path(src) == owner_path:
            tries[0] += 1
            if record_is_gone and owner_path.exists():
                real_unlink(owner_path)
            if tries[0] == 1 and not record_is_gone:
                raise OSError(errno.EIO, "Input/output error", str(src), None, str(dst))
            if tries[0] < 10:
                raise FileNotFoundError(errno.ENOENT, "No such file", str(src), None, str(dst))
        real_rename(src, dst, **kwargs)

    def stale_listdir(target: str | os.PathLike[str] = ".") -> list[str]:
        names = real_listdir(target)
        if record_is_gone and Path(target) == lock_path and not names:
            return [owner_path.name]
        return names

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr(ml, "_LOCKTMP_RACE_RETRIES", 3)
    monkeypatch.setattr("os.rename", failing_rename)
    monkeypatch.setattr("os.listdir", stale_listdir)
    assert handle.release() is not record_is_gone
    # A real loss is noticed long before the ten tries that a held lock survives.
    assert tries[0] < 5 if record_is_gone else tries[0] == 10


@pytest.mark.skipif(sys.platform == "win32", reason="Linux-only code: needs a no-follow utime")
@pytest.mark.parametrize(
    ("step", "timeout"), [("release", 5.0), ("acquire", 5.0), ("acquire", 0.0)]
)
def test_linux_smb_phantom_locktmp_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str, timeout: float
) -> None:
    """
    The Linux SMB client can keep showing a `.locktmp` that is gone on the server. Only a
    rename onto it clears that.
    """
    lock_path = tmp_path / f"{'phantom' * 32}.lock"
    locktmp = _locktmp(lock_path)
    a_dir = os.lstat(tmp_path)
    real_mkdir, real_lstat, real_rename = os.mkdir, os.lstat, os.rename
    phantom = [False]

    def mkdir(target: Any, *args: Any, **kwargs: Any) -> None:
        if phantom[0] and Path(target) == locktmp:
            raise FileExistsError(errno.EEXIST, "File exists", str(target))
        real_mkdir(target, *args, **kwargs)

    def lstat(target: Any, **kwargs: Any) -> os.stat_result:
        if phantom[0] and Path(target) == locktmp:
            return a_dir
        return real_lstat(target, **kwargs)

    def rename(src: Any, dst: Any, **kwargs: Any) -> None:
        real_rename(src, dst, **kwargs)
        if Path(dst) == locktmp:
            phantom[0] = False

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr("os.mkdir", mkdir)
    monkeypatch.setattr("os.lstat", lstat)
    monkeypatch.setattr("os.rename", rename)
    phantom[0] = step == "acquire"
    replacements: list[str] = []
    real_replace = ml._replace_phantom_locktmp

    def replace(path: Path) -> bool:
        before = set(os.listdir(tmp_path))
        real_mkdir_now = os.mkdir

        def spy(target: Any, *args: Any, **kwargs: Any) -> None:
            real_mkdir_now(target, *args, **kwargs)
            replacements.extend(set(os.listdir(tmp_path)) - before)

        with monkeypatch.context() as patched:
            patched.setattr("os.mkdir", spy)
            return real_replace(path)

    monkeypatch.setattr(ml, "_replace_phantom_locktmp", replace)
    handle = acquire_mkdir_lock(lock_path, timeout=timeout)
    assert not phantom[0]
    phantom[0] = step == "release"
    assert handle.release() is True
    assert not phantom[0]
    assert list(tmp_path.iterdir()) == []
    # A leftover of a killed process must match the documented `.gitignore` pattern.
    assert len(replacements) == 1
    assert Path(replacements[0]).match(".*.locktmp")


def test_linux_smb_repeated_try_locks_read_the_record_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A try-lock loop must not keep the record open, which would refuse the release rename."""
    lock_path = tmp_path / "polled.lock"
    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    with mkdir_lock(lock_path) as held:
        reads = _count_record_reads(monkeypatch, lock_path)
        for _ in range(5):
            with pytest.raises(LockTimeoutError) as exc_info:
                acquire_mkdir_lock(lock_path, timeout=0)
            assert exc_info.value.holder_token == held.token
        assert len(reads) == 1


def test_linux_smb_refused_reclaim_does_not_reopen_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Several waiters that reclaim one dead lock must not refuse each other's renames."""
    lock_path = tmp_path / "refused.lock"
    _leave_dead_lock(lock_path)
    reads = _count_record_reads(monkeypatch, lock_path)
    real_rename = os.rename
    refused = [0]

    def refuse_five_times(src: Any, dst: Any, **kwargs: Any) -> None:
        if Path(src).parent == lock_path and refused[0] < 5:
            refused[0] += 1
            raise OSError(errno.EIO, "Input/output error", str(src), None, str(dst))
        real_rename(src, dst, **kwargs)

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr("os.rename", refuse_five_times)
    handle = acquire_mkdir_lock(lock_path, timeout=1.9)
    assert refused == [5]
    assert len(reads) == 1
    assert handle.release() is True


def test_linux_smb_failed_acquire_shares_one_limit_for_its_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An interrupt right after the lock was taken must not wait for the limit three times."""
    lock_path = tmp_path / "interrupted.lock"
    real_rename = os.rename

    def refuse_retire(src: Any, dst: Any, **kwargs: Any) -> None:
        if Path(src).parent == lock_path:
            raise OSError(errno.EIO, "Input/output error", str(src), None, str(dst))
        real_rename(src, dst, **kwargs)

    def interrupted(*_args: Any, **_kwargs: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    monkeypatch.setattr(ml, "_SMB_LEAKED_HANDLE_WAIT_S", 2.0)
    monkeypatch.setattr("os.rename", refuse_retire)
    monkeypatch.setattr(ml, "_maybe_prune_expired_sidecars", interrupted)
    began = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        acquire_mkdir_lock(lock_path)
    assert 1.9 < time.monotonic() - began < 3.9


def test_linux_smb_release_rechecks_transient_non_directory_lstat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    `strif-13by`: a single transient non-directory `os.lstat` reading on Linux SMB during
    `release()` (initial inspection, pre-rename check, or direct-unlink fallback) must be
    rechecked before raising `NotADirectoryError` and stranding the lock. Real regular files
    and non-SMB mounts still raise `NotADirectoryError` immediately.
    """
    lock_path = tmp_path / "smb_release_non_dir.lock"
    reg_file = tmp_path / "regular_release"
    reg_file.write_text("x", encoding="utf-8")
    real_lstat = os.lstat
    on_smb = [True]
    stale_reads = [0]

    def _smb_mount(_p: Path) -> bool:
        return on_smb[0]

    def stale_lstat(p: os.PathLike[str] | str, *, dir_fd: int | None = None) -> os.stat_result:
        if Path(p) == lock_path and stale_reads[0] > 0:
            stale_reads[0] -= 1
            return real_lstat(reg_file)
        return real_lstat(p, dir_fd=dir_fd)

    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _smb_mount)

    # 1. Transient non-dir reading on release() initial inspection recovers cleanly.
    lease = acquire_mkdir_lock(lock_path, timeout=5.0)
    monkeypatch.setattr("os.lstat", stale_lstat)
    stale_reads[0] = 2
    assert lease.release() is True
    assert stale_reads == [0]
    assert not lock_path.exists()

    # 2. Transient non-dir reading on mid-inspection `_lstat_live_dir` calls (#2/#3) and on
    # pre-rename `lstat` (#4) inside `_retire_lock` must not return False (`LockLostError`) or raise.
    for target_call in (2, 3, 4):
        monkeypatch.setattr("os.lstat", real_lstat)
        lease2 = acquire_mkdir_lock(lock_path, timeout=5.0)
        calls_seen = [0]

        def stale_on_call(
            p: os.PathLike[str] | str,
            *,
            dir_fd: int | None = None,
            hit: int = target_call,
            counter: list[int] = calls_seen,
        ) -> os.stat_result:
            if Path(p) == lock_path:
                counter[0] += 1
                if counter[0] == hit:
                    return real_lstat(reg_file)
            return real_lstat(p, dir_fd=dir_fd)

        monkeypatch.setattr("os.lstat", stale_on_call)
        assert lease2.release() is True
        assert calls_seen[0] > target_call
        assert not lock_path.exists()

    # 3. Transient non-dir reading on `.locktmp/` and syscall ENOTDIR on retire rename/unlink.
    monkeypatch.setattr("os.lstat", real_lstat)
    locktmp_path = _locktmp(lock_path)
    lease_lt = acquire_mkdir_lock(lock_path, timeout=5.0)
    locktmp_path.mkdir(exist_ok=True)
    lt_stale = [1]

    def stale_locktmp_lstat(
        p: os.PathLike[str] | str, *, dir_fd: int | None = None
    ) -> os.stat_result:
        if Path(p) == locktmp_path and lt_stale[0] > 0:
            lt_stale[0] -= 1
            return real_lstat(reg_file)
        return real_lstat(p, dir_fd=dir_fd)

    real_rename = os.rename
    retire_enotdir = [1]

    def enotdir_once_on_retire(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(src).parent == lock_path and retire_enotdir[0] > 0:
            retire_enotdir[0] -= 1
            raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(src), None, str(dst))
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr("os.lstat", stale_locktmp_lstat)
    monkeypatch.setattr("os.rename", enotdir_once_on_retire)
    assert lease_lt.release() is True
    assert lt_stale == [0]
    assert retire_enotdir == [0]
    assert not lock_path.exists()
    monkeypatch.setattr("os.rename", real_rename)

    # 4. Bug 3: lost-reply own-lock commit followed by transient SMB `S_IFREG` inspection
    # recognizes our own token and commits instead of stranding the lock with timeout=0.
    monkeypatch.setattr("os.lstat", real_lstat)
    lost_lock = tmp_path / "smb_lost_reply_non_dir.lock"
    lost_hits = [0]
    lost_stale = [0]

    def lost_reply_eexist_then_stale(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(dst) == lost_lock and lost_hits[0] == 0:
            lost_hits[0] += 1
            real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            lost_stale[0] = 2
            raise FileExistsError(errno.EEXIST, "File exists", str(dst))
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def stale_lost_lstat(p: os.PathLike[str] | str, *, dir_fd: int | None = None) -> os.stat_result:
        if Path(p) == lost_lock and lost_stale[0] > 0:
            lost_stale[0] -= 1
            return real_lstat(reg_file)
        return real_lstat(p, dir_fd=dir_fd)

    monkeypatch.setattr("os.rename", lost_reply_eexist_then_stale)
    monkeypatch.setattr("os.lstat", stale_lost_lstat)
    with mkdir_lock(lost_lock, timeout=0.0):
        assert lost_hits == [1]
        assert lost_stale == [0]
    assert not lost_lock.exists()
    monkeypatch.setattr("os.rename", real_rename)

    # 5. Bug 4a: SMB EIO on `os.lstat(path)` BEFORE `os.unlink` inside `_retire_via_direct_unlink`
    # must NOT arm lost-reply unlink reconciliation or mask an external release (LockLostError).
    monkeypatch.setattr("os.lstat", real_lstat)
    masked_lock = tmp_path / "smb_lstat_eio_no_mask.lock"
    lease_masked = acquire_mkdir_lock(masked_lock, timeout=5.0)
    owner_name = ml._owner_filename(lease_masked.token)
    lstat_eio_once = [1]

    def lstat_eio_and_external_release(
        p: os.PathLike[str] | str, *, dir_fd: int | None = None
    ) -> os.stat_result:
        if Path(p) == masked_lock and lstat_eio_once[0] > 0:
            lstat_eio_once[0] -= 1
            # Simulate another actor releasing the lock right when our pre-unlink lstat hits EIO.
            (masked_lock / owner_name).unlink()
            masked_lock.rmdir()
            raise OSError(errno.EIO, "Input/output error", str(p))
        return real_lstat(p, dir_fd=dir_fd)

    monkeypatch.setattr("os.lstat", lstat_eio_and_external_release)
    assert (
        ml._retire_via_direct_unlink(
            masked_lock, owner_name=owner_name, effective_deadline=time.monotonic() + 1.0
        )
        is False
    )
    assert lstat_eio_once == [0]

    # 6. Real regular file on SMB still raises NotADirectoryError on release_mkdir_lock.
    monkeypatch.setattr("os.lstat", real_lstat)
    with pytest.raises(NotADirectoryError):
        release_mkdir_lock(reg_file, token=lease_lt.token)

    # 7. Off SMB, the first non-dir reading during release() is authoritative.
    on_smb[0] = False
    lease3 = acquire_mkdir_lock(lock_path, timeout=5.0)
    monkeypatch.setattr("os.lstat", stale_lstat)
    stale_reads[0] = 1
    with pytest.raises(NotADirectoryError):
        lease3.release()
    monkeypatch.setattr("os.lstat", real_lstat)
    assert release_mkdir_lock(lock_path, token=lease3.token) is True


def test_commit_rename_transient_enoent_revalidates_and_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    strif-zc3f regression: shared/virtualized mounts (such as 9p) can return a transient
    `FileNotFoundError` from `os.rename(stage, lock)` while both `<parent>` and `stage`
    remain intact. Revalidating and retrying up to 3 times recovers cleanly; lost-reply
    commits reconcile even if `stage` looked cached; persistent `ENOENT` or a missing
    parent still raises `FileNotFoundError`.
    """
    real_rename = os.rename
    real_exists = Path.exists

    # 1. Transient ENOENT (2x) while parent and stage exist -> retries and acquires cleanly.
    lock_path = tmp_path / "ninep.lock"
    enoent_left = [2]

    def transient_enoent_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_path and enoent_left[0] > 0:
            enoent_left[0] -= 1
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(src))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", transient_enoent_rename)
    lease = acquire_mkdir_lock(lock_path, timeout=2.0)
    monkeypatch.setattr("os.rename", real_rename)
    assert enoent_left == [0]
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []

    # 2. Lost-reply commit where rename actually succeeded on server while stale cache says stage exists.
    lost_lock = tmp_path / "ninep_lost.lock"
    stale_stage: list[Path | None] = [None]

    def lost_reply_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == lost_lock:
            real_rename(src, dst, *args, **kwargs)
            stale_stage[0] = Path(src)
            raise FileNotFoundError(errno.ENOENT, "lost reply", str(src))
        real_rename(src, dst, *args, **kwargs)

    def stale_cached_exists(self: Path) -> bool:
        if stale_stage[0] is not None and self == stale_stage[0]:
            return True
        return real_exists(self)

    monkeypatch.setattr("os.rename", lost_reply_rename)
    monkeypatch.setattr(Path, "exists", stale_cached_exists)
    lease2 = acquire_mkdir_lock(lost_lock, timeout=2.0)
    monkeypatch.setattr("os.rename", real_rename)
    monkeypatch.setattr(Path, "exists", real_exists)
    assert lease2.release() is True
    assert list(tmp_path.iterdir()) == []

    # 3. Persistent ENOENT (>3 retries) raises FileNotFoundError loudly and cleans up stage.
    stuck_lock = tmp_path / "ninep_stuck.lock"
    calls = [0]

    def always_enoent_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == stuck_lock:
            calls[0] += 1
            raise FileNotFoundError(errno.ENOENT, "persistent enoent", str(src))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", always_enoent_rename)
    with pytest.raises(FileNotFoundError):
        acquire_mkdir_lock(stuck_lock, timeout=2.0)
    monkeypatch.setattr("os.rename", real_rename)
    assert calls == [4]
    assert list(tmp_path.iterdir()) == []

    # 4. Missing parent directory raises FileNotFoundError immediately on attempt 1.
    gone_parent = tmp_path / "vanishing_parent"
    gone_parent.mkdir()
    gone_lock = gone_parent / "app.lock"
    gone_calls = [0]

    def remove_parent_and_enoent(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == gone_lock:
            gone_calls[0] += 1
            shutil.rmtree(gone_parent)
            raise FileNotFoundError(errno.ENOENT, "parent gone", str(dst))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", remove_parent_and_enoent)
    with pytest.raises(FileNotFoundError):
        acquire_mkdir_lock(gone_lock, timeout=2.0)
    monkeypatch.setattr("os.rename", real_rename)
    assert gone_calls == [1]


def _patch_stale_dir(
    monkeypatch: pytest.MonkeyPatch, stale: Path, uses: Callable[[str, str], bool]
) -> list[int]:
    """
    Make `mkdir`/`rename` calls selected by `uses(src, dst)` fail with `ENOENT` until `stale`'s
    timestamp is set, as an NFSv4 client does while a directory delegation hides that another
    mount replaced the directory (strif-67ga). Returns a one-item count of failures.
    """
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _never_local)
    failures = [0]
    is_stale = [True]
    real_mkdir, real_rename, real_utime = os.mkdir, os.rename, os.utime

    def fail_if_stale(src: Any, dst: Any) -> None:
        if is_stale[0] and uses(str(src), str(dst)):
            failures[0] += 1
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(dst))

    def fake_mkdir(path: Any, *args: Any, **kwargs: Any) -> None:
        fail_if_stale("", path)
        real_mkdir(path, *args, **kwargs)

    def fake_rename(src: Any, dst: Any) -> None:
        fail_if_stale(src, dst)
        real_rename(src, dst)

    def fake_utime(path: Any, *args: Any, **kwargs: Any) -> None:
        real_utime(path, *args, **kwargs)
        if Path(path) == stale:
            is_stale[0] = False

    monkeypatch.setattr(os, "mkdir", fake_mkdir)
    monkeypatch.setattr(os, "rename", fake_rename)
    monkeypatch.setattr(os, "utime", fake_utime)
    monkeypatch.setattr(os, "supports_follow_symlinks", os.supports_follow_symlinks | {fake_utime})
    return failures


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux NFS client behavior")
def test_acquire_recovers_from_stale_cached_locktmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "x.lock"
    locktmp = tmp_path / ".x.lock.locktmp"
    locktmp.mkdir()
    (locktmp / "retire-foreign.json").touch()  # Keeps `.locktmp` from being removed.
    failures = _patch_stale_dir(
        monkeypatch, locktmp, lambda _src, dst: Path(dst).name.startswith("stage-")
    )
    with mkdir_lock(lock_path, timeout=0.5):
        assert lock_path.is_dir()
    assert failures == [1]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux NFS client behavior")
def test_release_recovers_from_stale_cached_locktmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "x.lock"
    held = acquire_mkdir_lock(lock_path)
    failures = _patch_stale_dir(
        monkeypatch,
        tmp_path / ".x.lock.locktmp",
        lambda _src, dst: Path(dst).name.startswith("retire-"),
    )
    # The failed rename also makes the client see <lock> as empty until it is refreshed.
    refreshed: list[Path] = []
    real_drop: Callable[..., None] = ml._drop_stale_dir_cache

    def record_drop(*dirs: Path) -> None:
        refreshed.extend(dirs)
        real_drop(*dirs)

    monkeypatch.setattr(ml, "_drop_stale_dir_cache", record_drop)
    assert held.release() is True
    assert failures == [1]
    assert lock_path in refreshed
    assert not lock_path.exists()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux NFS client behavior")
@pytest.mark.parametrize("stale_errno", [errno.ENOENT, errno.ESTALE, None])
def test_acquire_recovers_from_stale_cached_lock_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stale_errno: int | None
) -> None:
    """
    A dead holder's `<lock>` that this mount sees as absent, `ESTALE`, or (`None`) empty until a
    timestamp is set (strif-67ga): the parent's, or its own if it looks empty.
    Without the refresh, acquire times out on a dead lock.
    """
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _never_local)
    lock_path = tmp_path / "x.lock"
    code = f"import os, strif; strif.acquire_mkdir_lock({str(lock_path)!r}); os._exit(0)"
    subprocess.run([sys.executable, "-c", code], check=True)

    is_stale = [True]
    needs_touch = lock_path if stale_errno is None else tmp_path
    real_lstat, real_utime = os.lstat, os.utime
    real_listdir = cast("Callable[[Any], list[str]]", os.listdir)

    def fake_listdir(path: Any) -> list[str]:
        if is_stale[0] and stale_errno is None and Path(path) == lock_path:
            return []
        return real_listdir(path)

    def fake_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if is_stale[0] and stale_errno is not None and Path(path) == lock_path:
            raise OSError(stale_errno, os.strerror(stale_errno), str(path))
        return real_lstat(path, *args, **kwargs)

    def fake_utime(path: Any, *args: Any, **kwargs: Any) -> None:
        real_utime(path, *args, **kwargs)
        if Path(path) == needs_touch:
            is_stale[0] = False

    monkeypatch.setattr(os, "lstat", fake_lstat)
    monkeypatch.setattr(os, "listdir", fake_listdir)
    monkeypatch.setattr(os, "utime", fake_utime)
    with mkdir_lock(lock_path, timeout=2, poll_interval=0.01):
        assert is_stale == [False]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX errno injection")
@pytest.mark.parametrize(
    ("reported", "receipt_fails"),
    [
        (errno.EACCES, False),
        (errno.EBUSY, False),
        (errno.ENOENT, True),
        (errno.EIO, False),
        (errno.ETIMEDOUT, False),
        (errno.EINTR, False),
    ],
)
def test_release_is_not_lost_if_the_retire_rename_ran_but_reported_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reported: int, receipt_fails: bool
) -> None:
    """The receipt in `.locktmp` proves the release, also if its first read fails."""
    lock_path = tmp_path / "x.lock"
    held = acquire_mkdir_lock(lock_path)
    real_rename, real_receipt = os.rename, ml._verify_retire_receipt
    calls = {"rename": 0, "receipt": 0}

    def rename(src: Any, dst: Any, **kwargs: Any) -> None:
        real_rename(src, dst, **kwargs)
        calls["rename"] += 1
        raise OSError(reported, os.strerror(reported), str(src), None, str(dst))

    def receipt(locktmp: Path, retire_name: str, *, token: str) -> bool:
        calls["receipt"] += 1
        if receipt_fails and calls["receipt"] == 1:
            return False
        return real_receipt(locktmp, retire_name, token=token)

    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(ml, "_verify_retire_receipt", receipt)
    assert held.release() is True
    assert calls["rename"] == 1
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX errno injection")
def test_release_on_a_full_disk_survives_one_wrong_missing_file_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "x.lock"
    held = acquire_mkdir_lock(lock_path)
    real_mkdir, real_unlink = os.mkdir, os.unlink
    wrong = [0]

    def mkdir(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path) == _locktmp(lock_path):
            raise OSError(errno.ENOSPC, "No space left on device", str(path))
        real_mkdir(path, *args, **kwargs)

    def unlink(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path).parent == lock_path and not wrong[0]:
            wrong[0] += 1
            raise FileNotFoundError(errno.ENOENT, "No such file", str(path))
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", mkdir)
    monkeypatch.setattr(os, "unlink", unlink)
    assert held.release() is True
    assert wrong == [1]
    assert not lock_path.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX errno injection")
@pytest.mark.parametrize("full_disk", [False, True])
def test_release_survives_two_wrong_missing_file_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, full_disk: bool
) -> None:
    lock_path = tmp_path / "x.lock"
    held = acquire_mkdir_lock(lock_path)
    real_mkdir, real_lstat = os.mkdir, os.lstat
    wrong = [0]
    armed = [not full_disk]

    def mkdir(path: Any, *args: Any, **kwargs: Any) -> None:
        if full_disk and Path(path) == _locktmp(lock_path):
            armed[0] = True
            raise OSError(errno.ENOSPC, "No space left on device", str(path))
        real_mkdir(path, *args, **kwargs)

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if armed[0] and Path(path) == lock_path and wrong[0] < 2:
            wrong[0] += 1
            raise FileNotFoundError(errno.ENOENT, "No such file", str(path))
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", mkdir)
    monkeypatch.setattr(os, "lstat", lstat)
    assert held.release() is True
    assert wrong == [2]
    assert not lock_path.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX errno injection")
def test_full_disk_release_finds_the_receipt_of_its_own_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The retire rename runs but reports `ENOSPC`, and the first read of the receipt fails."""
    lock_path = tmp_path / "x.lock"
    held = acquire_mkdir_lock(lock_path)
    real_rename, real_receipt = os.rename, ml._verify_retire_receipt
    reads = [0]

    def rename(src: Any, dst: Any, **kwargs: Any) -> None:
        real_rename(src, dst, **kwargs)
        raise OSError(errno.ENOSPC, "No space left on device", str(src), None, str(dst))

    def receipt(locktmp: Path, retire_name: str, *, token: str) -> bool:
        reads[0] += 1
        return reads[0] > 1 and real_receipt(locktmp, retire_name, token=token)

    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(ml, "_verify_retire_receipt", receipt)
    assert held.release() is True
    assert reads == [2]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX errno injection")
@pytest.mark.parametrize("wrong_parent", [False, True])
@pytest.mark.parametrize("timeout", [0.0, 5.0])
def test_acquire_never_leaves_its_own_lock_behind_after_a_lost_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timeout: float, wrong_parent: bool
) -> None:
    """
    The publishing rename runs but reports `ENOENT`, and the next look at `<lock>` or its parent
    wrongly says "missing". `acquire` must then hold that lock, or fail and leave it free.
    """
    lock_path = tmp_path / "x.lock"
    wrong_path = tmp_path if wrong_parent else lock_path
    real_rename, real_lstat, real_stat = os.rename, os.lstat, os.stat
    published: list[str] = []
    wrong = [0]

    def rename(src: Any, dst: Any, **kwargs: Any) -> None:
        real_rename(src, dst, **kwargs)
        if Path(dst) == lock_path and not published:
            published.append(Path(src).name.removeprefix("stage-"))
            raise FileNotFoundError(errno.ENOENT, "No such file", str(src), None, str(dst))

    def looks_missing(path: Any) -> bool:
        if isinstance(path, int) or not published or wrong[0] or Path(path) != wrong_path:
            return False
        wrong[0] += 1
        return True

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if not wrong_parent and looks_missing(path):
            raise FileNotFoundError(errno.ENOENT, "No such file", str(path))
        return real_lstat(path, *args, **kwargs)

    def is_dir(path: Path) -> bool:
        return not (wrong_parent and looks_missing(path)) and stat.S_ISDIR(real_stat(path).st_mode)

    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(Path, "is_dir", is_dir)
    expect = FileNotFoundError if wrong_parent else LockTimeoutError if timeout == 0 else None
    if expect is None:
        held = acquire_mkdir_lock(lock_path, timeout=timeout)
        assert [held.token] == published, "acquire did not adopt the lock that it had published"
        assert held.release() is True
    else:
        with pytest.raises(expect):
            acquire_mkdir_lock(lock_path, timeout=timeout)
    assert wrong == [1]
    assert list(tmp_path.iterdir()) == []


def _failed_acquire_state(lock_path: Path, *unsettled: str) -> Any:
    return ml._AcquireState(
        path=lock_path,
        timeout=0.0,
        poll_interval=0.01,
        reclaim_dead=True,
        fsync=False,
        retention_s=300.0,
        deadline=time.monotonic(),
        token=ml._new_lock_token(),
        unsettled_tokens=list(unsettled),
    )


@pytest.mark.parametrize("current_stage_attempted", [False, True])
@pytest.mark.parametrize("unreadable", [False, True])
@pytest.mark.parametrize("foreign_file", [False, True])
def test_rollback_releases_the_lock_of_an_earlier_stage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    current_stage_attempted: bool,
    unreadable: bool,
    foreign_file: bool,
) -> None:
    lock_path = tmp_path / "x.lock"
    held = acquire_mkdir_lock(lock_path)
    state = _failed_acquire_state(lock_path, held.token)
    if current_stage_attempted:
        state.rename_attempted = True
        state.stage_stat = os.lstat(tmp_path)
    if foreign_file:
        (lock_path / "notes.txt").touch()
    real_inspect = ml._inspect_lock_path

    def inspect(path: Path, **kwargs: Any) -> Any:
        if unreadable and not kwargs.get("raise_on_error"):
            return ml._LockInspection(kind="io_error", detail="Input/output error")
        return real_inspect(path, **kwargs)

    monkeypatch.setattr(ml, "_inspect_lock_path", inspect)
    ml._rollback_failed_acquire(state, RuntimeError())
    assert not (lock_path / f"owner-{held.token}.json").exists()


@pytest.mark.parametrize("content", ["held", "foreign_dir", "file", "missing", "no_parent"])
def test_rollback_leaves_other_content_alone_and_adds_no_note(tmp_path: Path, content: str) -> None:
    """A vanished stage does not mean that `<lock>` may hold a record of this call."""
    lock_path = tmp_path / "x.lock"
    if content == "held":
        acquire_mkdir_lock(lock_path)
    elif content == "foreign_dir":
        lock_path.mkdir()
        (lock_path / "a.txt").touch()
        (lock_path / "b.txt").touch()
    elif content == "file":
        lock_path.touch()
    elif content == "no_parent":
        lock_path = tmp_path / "gone" / "x.lock"
    before = sorted(tmp_path.rglob("*"))
    exc = RuntimeError()
    ml._rollback_failed_acquire(_failed_acquire_state(lock_path, ml._new_lock_token()), exc)
    assert not getattr(exc, "__notes__", [])
    assert sorted(tmp_path.rglob("*")) == before


def test_a_stage_lost_during_the_wait_is_remembered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _failed_acquire_state(tmp_path / "x.lock")
    state.deadline += 5.0
    assert ml._ensure_fresh_stage(state)
    assert state.stage_dir is not None
    token = state.token
    shutil.rmtree(state.stage_dir)
    monkeypatch.setattr(ml, "_STAGE_REFRESH_INTERVAL_S", 0.0)
    assert not ml._ensure_fresh_stage(state)
    assert state.unsettled_tokens == [token]


def test_an_interrupt_after_adopting_an_earlier_stage_releases_the_lock(tmp_path: Path) -> None:
    lock_path = tmp_path / "x.lock"
    held = acquire_mkdir_lock(lock_path)
    state = _failed_acquire_state(lock_path, held.token)
    assert ml._is_own_committed_inspection(state, ml._inspect_lock_path(lock_path))
    assert state.token == held.token
    ml._rollback_failed_acquire(state, KeyboardInterrupt())
    assert list(tmp_path.iterdir()) == []


def test_release_does_not_open_the_record_of_another_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "x.lock"
    with mkdir_lock(lock_path):
        reads = _count_record_reads(monkeypatch, lock_path)
        assert release_mkdir_lock(lock_path, token=ml._new_lock_token()) is False
        # A waiter that lost the race to reclaim a dead holder's lock.
        dead = ml._LockInspection(kind="valid", info={"token": ml._new_lock_token()})
        assert ml._reclaim_dead_lock(lock_path, dead, own_uid=None) == "failed"
        assert reads == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows handles a refused rename itself")
def test_linux_smb_refusals_before_and_after_a_holder_do_not_add_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / "x.lock"
    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", _always_true)
    with mkdir_lock(lock_path):
        state = _failed_acquire_state(lock_path)
        state.stage_stat = os.lstat(tmp_path)
        state.smb_denied_since = 1.0
        ml._handle_contention(state, None)
        assert state.smb_denied_since is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX errno injection")
@pytest.mark.parametrize("call", ["lstat", "listdir"])
@pytest.mark.parametrize("fault", [errno.ENOENT, errno.ENOTDIR])
def test_release_survives_one_wrong_answer_about_the_lock_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: str, fault: int
) -> None:
    """
    Fail each `lstat` or `listdir` of `<lock>` in turn during release. One wrong answer must
    never make release report a loss, or leave the lock held.
    """
    real_call: Callable[..., Any] = getattr(os, call)
    for nth in range(1, 20):
        lock_path = tmp_path / f"x{nth}.lock"
        held = acquire_mkdir_lock(lock_path)
        seen = [0]

        def faulty(
            path: Any,
            *args: Any,
            _lock: Path = lock_path,
            _seen: list[int] = seen,
            _nth: int = nth,
            **kwargs: Any,
        ) -> Any:
            if Path(path) == _lock:
                _seen[0] += 1
                if _seen[0] == _nth:
                    raise OSError(fault, os.strerror(fault), str(path))
            return real_call(path, *args, **kwargs)

        with monkeypatch.context() as patched:
            patched.setattr(os, call, faulty)
            try:
                released = held.release()
            except OSError:
                released = held.release()  # Raising is allowed when a retry then releases.
        assert released is True, f"{call} #{nth}"
        # An empty leftover directory means unlocked, so check that the lock is free.
        acquire_mkdir_lock(lock_path, timeout=0).release()
        if seen[0] < nth:
            assert nth > 1
            return
    raise AssertionError("release made more calls than this test covers")


def test_release_can_be_retried_after_the_parent_was_missing(tmp_path: Path) -> None:
    parent, moved = tmp_path / "parent", tmp_path / "moved"
    parent.mkdir()
    held = acquire_mkdir_lock(parent / "x.lock")
    parent.rename(moved)
    assert held.release() is False
    moved.rename(parent)
    assert held.release() is True
    assert list(parent.iterdir()) == []


def test_staging_failure_honors_the_timeout_and_names_the_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_mkdir = os.mkdir

    def no_stage(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path).name.startswith("stage-"):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
        real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", no_stage)
    for timeout in (0.0, 0.3):
        started = time.monotonic()
        with pytest.raises(LockTimeoutError, match="could not prepare the lock") as exc_info:
            acquire_mkdir_lock(tmp_path / "x.lock", timeout=timeout)
        assert time.monotonic() - started < timeout + 1.0
        assert "another process" not in str(exc_info.value)


def test_invalid_lock_message_never_advises_removal(tmp_path: Path) -> None:
    data_dir = tmp_path / "project-data"
    data_dir.mkdir()
    (data_dir / "important.db").write_text("x")
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(data_dir, timeout=0)
    assert "remove" not in str(exc_info.value)
    assert "check that this is the path" in str(exc_info.value)

    lock_path = tmp_path / "x.lock"
    held = acquire_mkdir_lock(lock_path)
    record = next(lock_path.iterdir())
    record.write_text(record.read_text().replace("mkdir_lock/v1.0", "mkdir_lock/v2.0"))
    with pytest.raises(LockTimeoutError, match="newer version.*do not remove it"):
        acquire_mkdir_lock(lock_path, timeout=0)
    assert held.lock_path.is_dir()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux NFS client behavior")
@pytest.mark.parametrize("operation", ["acquire", "release"])
def test_recovers_when_an_existing_locktmp_looks_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    """`mkdir(.locktmp)` says it exists, `lstat` says absent, until the parent is touched."""
    monkeypatch.setattr(ml, "_is_verified_local_filesystem", _never_local)
    lock_path = tmp_path / "x.lock"
    locktmp = tmp_path / ".x.lock.locktmp"
    held = acquire_mkdir_lock(lock_path) if operation == "release" else None
    locktmp.mkdir()
    (locktmp / "retire-foreign.json").touch()

    is_stale = [True]
    real_lstat, real_utime = os.lstat, os.utime

    def fake_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if is_stale[0] and Path(path) == locktmp:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
        return real_lstat(path, *args, **kwargs)

    def fake_utime(path: Any, *args: Any, **kwargs: Any) -> None:
        real_utime(path, *args, **kwargs)
        if Path(path) == tmp_path:
            is_stale[0] = False

    monkeypatch.setattr(os, "lstat", fake_lstat)
    monkeypatch.setattr(os, "utime", fake_utime)
    if held is None:
        held = acquire_mkdir_lock(lock_path, timeout=1)
    assert held.release() is True
    assert is_stale == [False]
    assert not lock_path.exists()


def test_live_host_and_machine_id_reflect_post_snapshot_rotation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    strif-2on4 regression: a running process (and any forked child) picks up a rotated
    hostname and machine ID immediately without clearing `_self_identity_cache`.
    """
    ml._clear_identity_cache()
    raw_id = [b"0123456789abcdef0123456789abcdef"]
    host_name = ["pre-snapshot.example"]

    def fake_platform_machine_id() -> bytes:
        return raw_id[0]

    monkeypatch.setattr(ml, "_platform_machine_id", fake_platform_machine_id)
    if hasattr(os, "uname"):

        def fake_uname() -> SimpleNamespace:
            return SimpleNamespace(nodename=host_name[0])

        monkeypatch.setattr(os, "uname", fake_uname)
    else:

        def fake_gethostname() -> str:
            return host_name[0]

        monkeypatch.setattr(ml.socket, "gethostname", fake_gethostname)

    before = ml._build_owner_identity()
    snap = ml._self_identity_cache
    assert snap is not None
    assert before["host"] == "pre-snapshot.example"
    assert before["machine_id"] == ml._hash_machine_id(raw_id[0])
    assert ml._probe_owner_liveness(before) is True

    # Simulate VM snapshot restore rotating `/etc/machine-id` and hostname in place.
    raw_id[0] = b"fedcba9876543210fedcba9876543210"
    host_name[0] = "post-snapshot-clone.example"
    after = ml._build_owner_identity()
    # Process-constant identity snapshot stayed cached, while host and machine_id updated live.
    assert ml._self_identity_cache is snap
    assert after["host"] == "post-snapshot-clone.example"
    assert after["machine_id"] == ml._hash_machine_id(raw_id[0])
    assert after["machine_id"] != before["machine_id"]
    # Pre-snapshot holder now fails closed as unknown rather than matching this clone.
    assert ml._probe_owner_liveness(before) is None
    assert ml._probe_owner_liveness(after) is True


def test_fqkj_enotdir_after_committed_rename_restage_sleep_and_reentrant_prune_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    strif-fqkj regressions:
    - X10: `NotADirectoryError` raised after `os.rename(stage, lock)` already committed rolls back.
    - X14: Repeated restaging sleeps instead of spinning without bound.
    - X15: `_last_prune_guard` is reentrant (safe if re-entered from a same-thread signal handler).
    """
    # X15: _last_prune_guard is reentrant on the same thread.
    # A fork handler replaces the guard, so check both. Never block: a plain lock would hang
    # here instead of failing.
    ml._after_fork_in_child()
    with ml._last_prune_guard:
        assert ml._last_prune_guard.acquire(blocking=False)
        ml._last_prune_guard.release()

    # X10: ENOTDIR raised after os.rename actually moved stage -> lock triggers outer rollback.
    lock_path = tmp_path / "enotdir_committed.lock"
    real_rename = os.rename

    def commit_then_enotdir(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(dst) == lock_path:
            real_rename(src, dst, *args, **kwargs)
            raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(dst))
        real_rename(src, dst, *args, **kwargs)

    def not_smb(_p: Path) -> bool:
        return False

    monkeypatch.setattr("os.rename", commit_then_enotdir)
    monkeypatch.setattr(ml, "_is_linux_smb_filesystem", not_smb)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(lock_path, timeout=1.0)
    monkeypatch.setattr("os.rename", real_rename)
    assert not lock_path.exists()
    assert list(tmp_path.iterdir()) == []

    # X14: Repeated restaging sleeps after the first immediate retry instead of spinning.
    spin_lock = tmp_path / "restage_spin.lock"
    sleeps: list[float] = []
    stage_attempts = [0]
    real_sleep = time.sleep

    def always_vanish(_state: Any) -> bool:
        stage_attempts[0] += 1
        return False

    def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        real_sleep(seconds)

    monkeypatch.setattr(ml, "_ensure_fresh_stage", always_vanish)
    monkeypatch.setattr(ml.time, "sleep", record_sleep)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(spin_lock, timeout=0.06)
    assert len(sleeps) >= 1
    assert stage_attempts[0] < 30


def test_ka9m_strict_rfc8259_json_and_u64_start_ticks() -> None:
    """
    strif-ka9m cross-language wire parity:
    - Reject non-standard RFC 8259 JSON constants (`NaN`/`Infinity`/`-Infinity`) everywhere,
      including unknown `v1.x` keys.
    - Bound `owner.start_ticks` to `[0, 2^64 - 1]`.
    """
    tok = "20261223T193000Z-123456-abc123def456"
    base_prefix = (
        f'{{"format":"mkdir_lock/v1.0","token":"{tok}",'
        f'"owner":{{"host":"worker-01","pid":42,"start_ticks":'
    )
    max_u64 = (1 << 64) - 1
    valid_raw = f"{base_prefix}{max_u64}}}}}".encode()
    parsed = ml._parse_owner_record(valid_raw, filename_token=tok)
    assert parsed is not None
    assert cast(dict[str, object], parsed["owner"])["start_ticks"] == max_u64

    overflow_raw = f"{base_prefix}{max_u64 + 1}}}}}".encode()
    assert ml._parse_owner_record(overflow_raw, filename_token=tok) is None

    for bad_const in ("NaN", "Infinity", "-Infinity"):
        raw = (
            f'{{"format":"mkdir_lock/v1.0","token":"{tok}",'
            f'"extra":{bad_const},"owner":{{"host":"worker-01","pid":42}}}}'
        ).encode()
        assert ml._parse_owner_record(raw, filename_token=tok) is None
        nested_raw = (
            f'{{"format":"mkdir_lock/v1.0","token":"{tok}",'
            f'"owner":{{"host":"worker-01","pid":42,"extra":{bad_const}}}}}'
        ).encode()
        assert ml._parse_owner_record(nested_raw, filename_token=tok) is None
