"""Tests for zero-dependency `mkdir_lock` directory mutex and stdlib liveness."""

from __future__ import annotations

import ast
import ctypes
import dataclasses
import errno
import importlib
import inspect
import json
import logging
import os
import pickle
import platform
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn, cast, final

import pytest

import strif
from strif import (
    DEFAULT_LOCK_POLL_INTERVAL_S,
    DEFAULT_LOCK_TIMEOUT_S,
    LOCK_FORMAT_VERSION,
    LOCK_INFO_FILE_NAME,
    LOCK_INSTANCE_ID_ENV,
    LockLostError,
    LockTimeoutError,
    MkdirLock,
    acquire_mkdir_lock,
    mkdir_lock,
    release_mkdir_lock,
)
from strif.mkdir_locking import (
    _LockInspection,  # pyright: ignore[reportPrivateUsage]
)

ml: Any = importlib.import_module("strif.mkdir_locking")


def _locktmp(lock_path: Path) -> Path:
    return lock_path.parent / f".{lock_path.name}.locktmp"


_LABELED_TOKENS: dict[str, str] = {}


def _tok(label: str) -> str:
    """A generated-grammar lock token, stable per label within a test session."""
    return _LABELED_TOKENS.setdefault(label, ml._new_lock_token())


def _operator_release(lock_path: Path) -> bool:
    """The documented operator procedure: read the holder's token, then release exactly it."""
    try:
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        token = rec["token"]
    except (OSError, ValueError, KeyError, TypeError):
        token = _tok("operator-unreadable")
    return release_mkdir_lock(lock_path, token=token)


def _dead_owner_identity(**overrides: object) -> dict[str, object]:
    owner: dict[str, object] = {
        "pid": 2147483647,
        "host": platform.node(),
        "boot_id": ml._local_boot_id(),
        "pidns": ml._local_pidns(),
        "timens": ml._local_timens(),
        "machine_id": ml._local_machine_id(),
        "instance_id": None,
        "create_time": 1.0,
        "start_ticks": None,
    }
    owner.update(overrides)
    return owner


def _write_owner_record(lock_path: Path, payload: dict[str, object]) -> None:
    lock_path.mkdir(parents=True, exist_ok=True)
    (lock_path / LOCK_INFO_FILE_NAME).write_text(json.dumps(payload), encoding="utf-8")


def _dead_owner_record(
    token: str | None = None,
    *,
    lock_name: str = "resource.lock",
    owner_overrides: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """A schema-valid `lock_info.json` record whose owner is a dead local PID."""
    return {
        "format": LOCK_FORMAT_VERSION,
        "lock_name": lock_name,
        "token": token if token is not None else ml._new_lock_token(),
        "owner": _dead_owner_identity(**(owner_overrides or {})),
    }


def _dead_guard_record(
    target_token: str,
    *,
    lock_name: str,
    owner_overrides: Mapping[str, object] | None = None,
    format_version: str = LOCK_FORMAT_VERSION,
) -> dict[str, object]:
    return {
        "format": format_version,
        "kind": "reclaim_guard",
        "lock_name": lock_name,
        "target_token": target_token,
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
def no_ambient_instance_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run every test, and the subprocesses it starts, without an inherited instance id."""
    monkeypatch.delenv(LOCK_INSTANCE_ID_ENV, raising=False)


@pytest.fixture(autouse=True)
def fresh_platform_caches() -> Iterator[None]:
    """
    Recompute the cached platform reads after each test. A test that impersonates another
    platform (`sys.platform = "win32"`) would otherwise leave the value it read cached for
    every later test, so a test's outcome could depend on which tests ran before it.
    """
    yield
    for name in ("_local_boot_id", "_local_machine_id", "_win_kernel32", "_macos_libc"):
        clear = getattr(getattr(ml, name), "cache_clear", None)
        if clear is not None:
            clear()


def test_mkdir_locking_is_zero_dependency_stdlib_only() -> None:
    """mkdir_locking.py is self-contained, imports only Python stdlib, and has no _liveness.py."""
    assert strif.__file__ is not None
    assert not (Path(strif.__file__).parent / "_liveness.py").exists()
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

    lower = source.lower()
    for forbidden in ("metaproc", "psutil"):
        assert forbidden not in lower, f"extraneous reference {forbidden!r} in {source_path}"

    top_level_exports = (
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
    assert set(ml.__all__) == set(top_level_exports)
    for name in top_level_exports:
        assert name in strif.__all__
        assert hasattr(strif, name)
        assert getattr(strif, name) is getattr(ml, name)

    # The submodule name differs from every export, so `import strif.mkdir_locking` binds the
    # module and `strif.mkdir_lock` is unambiguously the context manager function.
    import strif.mkdir_locking as mkdir_locking_module

    assert mkdir_locking_module is ml
    assert callable(strif.mkdir_lock)
    assert strif.mkdir_lock is ml.mkdir_lock
    assert LOCK_FORMAT_VERSION == "mkdir_lock/v1.0"

    assert DEFAULT_LOCK_TIMEOUT_S > 0
    assert DEFAULT_LOCK_POLL_INTERVAL_S > 0
    assert ml._QUARANTINE_RETENTION_S > 0
    assert LOCK_INFO_FILE_NAME == "lock_info.json"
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
        assert lease.pid == os.getpid()
        assert lock_path.is_dir()
        assert (lock_path / LOCK_INFO_FILE_NAME).is_file()
        assert list(lock_path.parent.iterdir()) == [lock_path]
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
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
        own = ml._build_owner_identity(instance_id=None)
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
            patched.setattr(ml, "_quarantine_dead_lock", fixed_outcome)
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
    """Two waiters racing on a dead lock's locktmp/stale-<token> cannot evict the winner's successor."""
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record(_tok("dead-token-0001")))

    w2_paused = threading.Event()
    w1_acquired = threading.Event()
    w2_finished = threading.Event()
    acquired: list[MkdirLock] = []
    errors: list[Exception] = []
    results_lock = threading.Lock()
    real_quarantine = ml._quarantine_dead_lock
    call_count = 0

    def gated_quarantine(
        path: Path,
        inspection: _LockInspection,
        *,
        instance_id: str | None,
        deadline: float | None = None,
        own_uid: int | None = None,
    ) -> str:
        nonlocal call_count
        with results_lock:
            call_count += 1
            num = call_count
        if num == 1:
            w2_paused.set()
            assert w1_acquired.wait(timeout=5.0)
        return real_quarantine(
            path, inspection, instance_id=instance_id, deadline=deadline, own_uid=own_uid
        )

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
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == w1.token
        tombstone = _locktmp(lock_path) / f"stale-{_tok('dead-token-0001')}"
        assert (tombstone / LOCK_INFO_FILE_NAME).is_file()
    finally:
        for lease in acquired:
            lease.release()


def test_expired_dead_lock_quarantine_refreshes_mtime_before_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dead lock >300s old gets mtime refreshed BEFORE rename so pruner cannot drop tombstone."""
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record(_tok("dead-old-tok")))
    old = time.time() - (ml._QUARANTINE_RETENTION_S + 300.0)
    os.utime(lock_path, (old, old))

    tombstone = _locktmp(lock_path) / f"stale-{_tok('dead-old-tok')}"
    real_rename = os.rename
    real_touch = ml._touch_dir_nofollow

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
        assert (tombstone / LOCK_INFO_FILE_NAME).is_file()
        b_done.set()
        tc.join(timeout=5.0)
        ta.join(timeout=5.0)
        assert not tc.is_alive()
        assert not ta.is_alive()

        assert len(holders) == 1 and holders[0][0] == "B"
        assert len(c_errors) == 1
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == lease_b.token
    finally:
        b_done.set()
        c_done.set()
        monkeypatch.setattr("os.rename", real_rename)
        monkeypatch.setattr(ml, "_touch_dir_nofollow", real_touch)
        for _, lease in holders:
            lease.release()


def test_direct_rename_aba_tombstone_blocks_second_reclaimer(tmp_path: Path) -> None:
    """Even bypassing lstat, non-empty locktmp/stale-<token> blocks a stalled waiter's os.rename."""
    lock_path = tmp_path / "resource.lock"
    _write_owner_record(lock_path, _dead_owner_record(_tok("dead-aba-tok")))
    snap1 = ml._inspect_lock_path(lock_path)
    snap2 = ml._inspect_lock_path(lock_path)
    assert snap1.kind == "valid"

    assert ml._quarantine_dead_lock(lock_path, snap1, instance_id=None) == "quarantined"
    w1 = acquire_mkdir_lock(lock_path, timeout=0.1)
    try:
        assert ml._quarantine_dead_lock(lock_path, snap2, instance_id=None) == "failed"
        tombstone = _locktmp(lock_path) / f"stale-{_tok('dead-aba-tok')}"
        with pytest.raises(OSError):
            os.rename(lock_path, tombstone)
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == w1.token
    finally:
        assert w1.release() is True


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
    with pytest.raises(LockTimeoutError, match=LOCK_INFO_FILE_NAME):
        acquire_mkdir_lock(nested_lock, timeout=0.04, poll_interval=0.01)
    assert keep.read_text(encoding="utf-8") == "intact"
    with pytest.raises(OSError, match=LOCK_INFO_FILE_NAME):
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
    """Windows NTFS directory junction (S_IFDIR + REPARSE_POINT) is never traversed or unlinked."""
    target = tmp_path / "victim_target"
    target.mkdir()
    victim_owner = target / LOCK_INFO_FILE_NAME
    victim_owner.write_text(json.dumps(_dead_owner_record(_tok("victim-tok"))), encoding="utf-8")

    junction_lock = tmp_path / "res.lock"
    junction_lock.symlink_to(target, target_is_directory=True)
    junc_locktmp = _locktmp(junction_lock)
    junc_locktmp.mkdir()
    junction_sidecar = junc_locktmp / f"stale-{ml._new_lock_token()}"
    junction_sidecar.symlink_to(target, target_is_directory=True)

    real_lstat = os.lstat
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

    monkeypatch.setattr(ml, "_PINNED_DIR_HANDLES", False)
    monkeypatch.setattr("os.lstat", win_junction_lstat)

    # 1. _remove_flat_dir refuses the junction and leaves victim_target/lock_info.json intact.
    with pytest.raises(NotADirectoryError):
        ml._remove_flat_dir(junction_sidecar)
    assert victim_owner.is_file()

    # 2. _prune_expired_sidecars skips the expired junction sidecar and never unlinks target.
    ml._prune_expired_sidecars(
        junction_lock,
        ml._QUARANTINE_RETENTION_S,
        now_s=time.time(),
        trust_dead=True,
        instance_id=None,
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
    live_overflow_rec: dict[str, object] = {
        "format": LOCK_FORMAT_VERSION,
        "token": _tok("live-overflow-tok"),
        "lock_name": "resource.lock",
        "owner": {
            "host": platform.node(),
            "boot_id": ml._local_boot_id(),
            "pidns": ml._local_pidns(),
            "timens": ml._local_timens(),
            "machine_id": ml._local_machine_id(),
            "instance_id": None,
            "pid": os.getpid(),
            "create_time": 10**400,
            "start_ticks": None,
        },
    }
    _write_owner_record(overflow_lock, live_overflow_rec)
    with pytest.raises(LockTimeoutError, match="invalid owner"):
        acquire_mkdir_lock(overflow_lock, timeout=0.0)
    with pytest.raises(OSError, match="invalid owner"):
        _operator_release(overflow_lock)
    assert (overflow_lock / LOCK_INFO_FILE_NAME).is_file()

    # 2. 5000-digit integer JSON triggers ValueError (int_max_str_digits) in json.loads.
    bigint_bytes = b'{"format":"mkdir_lock/v1.0","token":"bigint-tok","x":' + (b"9" * 5000) + b"}"
    assert ml._parse_lock_info(bigint_bytes) is None
    bigint_lock = tmp_path / "bigint.lock"
    bigint_lock.mkdir()
    (bigint_lock / LOCK_INFO_FILE_NAME).write_bytes(bigint_bytes)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(bigint_lock, timeout=0.0)

    # 3. Deeply nested JSON triggers RecursionError unless caught.
    nested_bytes = (b"[" * 5000) + (b"]" * 5000)
    assert ml._parse_lock_info(nested_bytes) is None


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
        if Path(path).name == LOCK_INFO_FILE_NAME:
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
        ml._prepare_stage_dir(lock_path, ml._new_lock_token(), instance_id=None)
    monkeypatch.setattr("os.close", real_close)
    monkeypatch.setattr("os.open", real_open)

    assert exc_info.value.errno == errno.ENOSPC
    assert not double_closed, f"fd was double-closed: {double_closed}"
    assert not open_fds, f"fd leaked: {open_fds}"
    assert not _locktmp(lock_path).exists(), "locktmp leaked after close() failure"


def test_windows_inspect_transient_oserror_race_and_owner_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows fallback re-lstats on OSError and caps lock_info.json reads."""
    lock_path = tmp_path / "winrace.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    real_open: Callable[..., Any] = Path.open
    injected = False

    def race_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        nonlocal injected
        if self == lock_path / LOCK_INFO_FILE_NAME and not injected:
            injected = True
            assert h1.release() is True
            raise PermissionError(errno.EACCES, "simulated WinError 32 during concurrent rename")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(ml, "_PINNED_DIR_HANDLES", False)
    monkeypatch.setattr(Path, "open", race_open)
    insp = ml._inspect_lock_path(lock_path)
    monkeypatch.setattr(Path, "open", real_open)
    assert not lock_path.exists()
    assert insp.kind == "absent"

    # Hard byte cap: even if lstat reports small st_size before file grows, read is bounded.
    oversized_lock = tmp_path / "oversized.lock"
    oversized_lock.mkdir()
    owner_file = oversized_lock / LOCK_INFO_FILE_NAME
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
    my_create_time, _ = ml._process_identity_times(os.getpid())
    assert my_create_time is not None
    assert ml._local_boot_id() is not None
    assert ml._probe_local_pid(os.getpid(), expected_create_time=my_create_time) is True

    # 1. Dead same-scope PID with reclaim_dead=False -> NEVER reclaimed.
    _write_owner_record(lock_path, _dead_owner_record(_tok("dead-no-reclaim")))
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
            "lock_name": "resource.lock",
            "owner": {
                "host": platform.node(),
                "boot_id": ml._local_boot_id(),
                "pidns": ml._local_pidns(),
                "timens": ml._local_timens(),
                "machine_id": ml._local_machine_id(),
                "instance_id": None,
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
            "lock_name": "resource.lock",
            "owner": {
                "host": platform.node(),
                "boot_id": ml._local_boot_id(),
                "pidns": ml._local_pidns(),
                "timens": ml._local_timens(),
                "machine_id": ml._local_machine_id(),
                "instance_id": None,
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

    # 5. Recycled PID (live PID with mismatched create_time) -> proven dead -> reclaimed.
    _write_owner_record(
        lock_path,
        {
            "format": LOCK_FORMAT_VERSION,
            "token": _tok("recycled-pid-1"),
            "lock_name": "resource.lock",
            "owner": {
                "host": platform.node(),
                "boot_id": ml._local_boot_id(),
                "pidns": ml._local_pidns(),
                "timens": ml._local_timens(),
                "machine_id": ml._local_machine_id(),
                "instance_id": None,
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
        record = _dead_owner_record(_tok(f"scope-{label}"), owner_overrides=overrides)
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
        assert ml._probe_owner_liveness(bad_owner, instance_id=None) is None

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

    # Boot ID comparison: +-5s tolerance for boot:<int>, exact equality for UUIDs.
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
            "lock_name": "resource.lock",
            "owner": {
                "host": platform.node(),
                "boot_id": ml._local_boot_id(),
                "pidns": None,
                "timens": ml._local_timens(),
                "machine_id": ml._local_machine_id(),
                "instance_id": None,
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
            "lock_name": "resource.lock",
            "owner": {
                "host": platform.node(),
                "boot_id": None,
                "pidns": "pid:[4026531836]",
                "timens": ml._local_timens(),
                "machine_id": ml._local_machine_id(),
                "instance_id": None,
                "pid": 2147483647,
                "create_time": 100.0,
                "start_ticks": None,
            },
        },
    )
    if sys.platform == "win32":
        # Windows compares no boot id: the known machine id scopes the dead PID's probe.
        lease = acquire_mkdir_lock(lock_path, timeout=0.0)
        assert lease.release() is True
    else:
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert _operator_release(lock_path) is True


def test_quarantine_retention_and_scaled_flat_sidecar_pruning(tmp_path: Path) -> None:
    lock_path = tmp_path / "resource.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    dead_tok = ml._new_lock_token()
    _write_owner_record(lock_path, _dead_owner_record(dead_tok, lock_name="resource.lock"))
    old = time.time() - 3600
    os.utime(lock_path, (old, old))

    expired_stale_tok = ml._new_lock_token()
    expired_stale = locktmp / f"stale-{expired_stale_tok}"
    _write_owner_record(
        expired_stale, _dead_owner_record(expired_stale_tok, lock_name="resource.lock")
    )
    stage_tok = ml._new_lock_token()
    expired_stage = locktmp / f"stage-{stage_tok}"
    _write_owner_record(expired_stage, _dead_owner_record(stage_tok, lock_name="resource.lock"))
    cleanup_id = ml._new_lock_token()
    expired_cleanup = locktmp / f"clean-{cleanup_id}"
    _write_owner_record(
        expired_cleanup, _dead_owner_record(_tok("cleanuptok"), lock_name="resource.lock")
    )
    unrelated_rel = tmp_path / ".resource.lock.rel-oldrel"
    _write_owner_record(
        unrelated_rel, _dead_owner_record(_tok("oldrel"), lock_name="resource.lock")
    )
    expired_mtime = time.time() - (ml._QUARANTINE_RETENTION_S + 60)
    for sidecar in (expired_stale, expired_stage, expired_cleanup, unrelated_rel):
        os.utime(sidecar, (expired_mtime, expired_mtime))

    external_target = tmp_path / "external_target"
    external_target.mkdir()
    (external_target / "keep.txt").write_text("safe", encoding="utf-8")
    symlink_tombstone = locktmp / f"stale-{ml._new_lock_token()}"
    symlink_tombstone.symlink_to(external_target, target_is_directory=True)

    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        fresh_tombstone = locktmp / f"stale-{dead_tok}"
        assert fresh_tombstone.is_dir()
        assert (fresh_tombstone / LOCK_INFO_FILE_NAME).is_file()
        assert not expired_stale.exists()
        assert not expired_stage.exists()
        assert not expired_cleanup.exists()
        # Sibling dirs outside .<name>.locktmp/ are never touched at all.
        assert (unrelated_rel / LOCK_INFO_FILE_NAME).is_file()
        assert symlink_tombstone.is_symlink()
        assert (external_target / "keep.txt").read_text(encoding="utf-8") == "safe"
    finally:
        lease.release()

    kept_tok = ml._new_lock_token()
    long_kept = locktmp / f"stale-{kept_tok}"
    _write_owner_record(long_kept, _dead_owner_record(kept_tok, lock_name="resource.lock"))
    os.utime(long_kept, (time.time() - 400, time.time() - 400))
    exp_tok = ml._new_lock_token()
    long_expired = locktmp / f"stale-{exp_tok}"
    _write_owner_record(long_expired, _dead_owner_record(exp_tok, lock_name="resource.lock"))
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
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == lease.token
        assert lease.ino == os.lstat(lock_path).st_ino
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
        path: Path, tok: str, *, instance_id: str | None
    ) -> tuple[Path, os.stat_result]:
        nonlocal vanished_once
        stage, st = real_prepare(path, tok, instance_id=instance_id)
        if not vanished_once:
            vanished_once = True
            ml._remove_flat_dir(stage)
        return stage, st

    monkeypatch.setattr(ml, "_prepare_stage_dir", vanish_once)
    lease = acquire_mkdir_lock(lock_path, timeout=0.5, poll_interval=0.01)
    monkeypatch.setattr(ml, "_prepare_stage_dir", real_prepare)
    try:
        assert vanished_once is True
        assert (lock_path / LOCK_INFO_FILE_NAME).is_file()
    finally:
        assert lease.release() is True

    holder = acquire_mkdir_lock(lock_path, timeout=0.5)
    stage_dirs: list[Path] = []
    refreshed_event = threading.Event()
    real_touch = ml._touch_dir_nofollow

    def track_and_backdate(
        path: Path, tok: str, *, instance_id: str | None
    ) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok, instance_id=instance_id)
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
        if Path(path).name.startswith("clean-") and rmdir_attempts < 2:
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
    not ml._PINNED_DIR_HANDLES,
    reason="POSIX dir_fd pinned inspection path only",
)
def test_local_stale_fd_inspection_race_never_synthesizes_unexpected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A waiter holding an old dir_fd across one release and a successor's acquire returns absent."""
    lock_path = tmp_path / "resource.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)

    w1_in_scan = threading.Event()
    h2_active = threading.Event()
    real_read_info = ml._read_lock_info_fd
    paused = False

    def hooked_read_info(
        dir_fd: int, *, raise_on_error: bool = False
    ) -> tuple[str, dict[str, object] | None, str]:
        nonlocal paused
        if not paused:
            paused = True
            w1_in_scan.set()
            assert h2_active.wait(timeout=5.0)
        return real_read_info(dir_fd, raise_on_error=raise_on_error)

    monkeypatch.setattr(ml, "_read_lock_info_fd", hooked_read_info)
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
        assert inspections[0].kind == "absent"
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == h2.token
    finally:
        assert h2.release() is True


def test_lease_release_raises_oserror_on_unreadable_lock_and_owner_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EACCES on lock_path or lock_info.json fails closed as unexpected and raises OSError."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        pytest.skip("chmod 000 does not deny root")

    lock_path = tmp_path / "unreadable.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.1)

    if ml._PINNED_DIR_HANDLES:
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

        owner_file = lock_path / LOCK_INFO_FILE_NAME
        owner_file.chmod(0o000)
        try:
            insp = ml._inspect_lock_path(lock_path)
            assert insp.kind == "unexpected"
            with pytest.raises(LockTimeoutError, match="cannot open"):
                acquire_mkdir_lock(lock_path, timeout=0.0)
            with pytest.raises(PermissionError):
                lease.release()
        finally:
            owner_file.chmod(0o644)
            assert lease.release() is True
    else:
        # Windows fallback: simulate unreadable lock_path / lock_info.json while directory still exists.
        real_path_open: Callable[..., Any] = Path.open

        def deny_owner_open(self: Path, *args: Any, **kwargs: Any) -> Any:
            if self == lock_path / LOCK_INFO_FILE_NAME:
                raise PermissionError("simulated Windows EACCES on lock_info.json")
            return real_path_open(self, *args, **kwargs)

        monkeypatch.setattr(Path, "open", deny_owner_open)
        try:
            insp = ml._inspect_lock_path(lock_path)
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
    """Expired non-empty stale-<id> is pruned during contention; fresh one blocks."""
    lock_path = tmp_path / "resource.lock"
    orphan_tok = ml._new_lock_token()
    _write_owner_record(lock_path, _dead_owner_record(orphan_tok, lock_name="resource.lock"))

    q_dir = _locktmp(lock_path) / f"stale-{orphan_tok}"
    _write_owner_record(q_dir, _dead_owner_record(orphan_tok, lock_name="resource.lock"))
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert q_dir.is_dir()

    old = time.time() - 10_000
    os.utime(q_dir, (old, old))
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        assert (lock_path / LOCK_INFO_FILE_NAME).is_file()
        assert (q_dir / LOCK_INFO_FILE_NAME).is_file()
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


def test_release_and_quarantine_monotonicity_under_windows_retry_tombstone_and_concurrency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows retry re-inspects, unified locktmp/stale-<token> blocks late release, concurrent release serializes."""
    lock_path = tmp_path / "mono.lock"
    real_rename = os.rename

    # 1. Windows PermissionError retry on release_mkdir_lock re-inspects and does NOT evict the successor.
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
            # Another actor removes the first holder and a successor acquires lock_path before the retry.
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
        json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_box[0].token
    )
    assert h2_box[0].release() is True

    # 2. Windows PermissionError retry on _quarantine_dead_lock re-inspects and does NOT evict the successor.
    _write_owner_record(lock_path, _dead_owner_record(_tok("dead-win-retry")))
    dead_snap = ml._inspect_lock_path(lock_path)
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
            ml._remove_flat_dir(tmp_det)
            h2_q.append(acquire_mkdir_lock(lock_path, timeout=0.5))
            raise PermissionError("simulated WinError 32 on quarantine")
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.rename", win_retry_race_quarantine)
    assert ml._quarantine_dead_lock(lock_path, dead_snap, instance_id=None) == "failed"
    monkeypatch.setattr("os.rename", real_rename)
    monkeypatch.undo()
    assert len(h2_q) == 1
    assert (
        json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_q[0].token
    )
    assert h2_q[0].release() is True

    # 3. Unified locktmp/stale-<token>: delayed release paused after post-guard inspection
    #    is blocked atomically by the tombstone and never touches the successor.
    dead_late_tok = _tok("dead-late-release-tok")
    _write_owner_record(lock_path, _dead_owner_record(dead_late_tok))
    real_inspect = ml._inspect_lock_path
    h2_late: list[MkdirLock] = []
    inspect_calls = 0

    def quarantine_after_post_guard_inspect(
        path: Path, *, raise_on_error: bool = False
    ) -> _LockInspection:
        nonlocal inspect_calls
        insp: _LockInspection = real_inspect(path, raise_on_error=raise_on_error)
        if path == lock_path:
            inspect_calls += 1
            # Call 1 is the initial inspection in release_mkdir_lock; call 2 is the
            # post-guard re-inspection right before os.rename.
            if inspect_calls == 2:
                monkeypatch.setattr(ml, "_inspect_lock_path", real_inspect)
                assert ml._quarantine_dead_lock(lock_path, insp, instance_id=None) == "quarantined"
                h2_late.append(acquire_mkdir_lock(lock_path, timeout=0.5))
        return insp

    monkeypatch.setattr(ml, "_inspect_lock_path", quarantine_after_post_guard_inspect)
    assert release_mkdir_lock(lock_path, token=dead_late_tok) is False
    monkeypatch.setattr(ml, "_inspect_lock_path", real_inspect)
    assert len(h2_late) == 1
    assert lock_path.is_dir()
    assert (_locktmp(lock_path) / f"stale-{dead_late_tok}").is_dir()
    assert (
        json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_late[0].token
    )
    assert h2_late[0].release() is True

    # 4. Concurrent in-process release() on the same MkdirLock never deletes the successor.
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
        json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))["token"]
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
        path: Path, tok: str, *, instance_id: str | None
    ) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok, instance_id=instance_id)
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

    # Displaced MkdirLock.release() on a different-inode dir lacking lock_info.json returns False.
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
    with pytest.raises(OSError, match=LOCK_INFO_FILE_NAME):
        _operator_release(lock_path)
    lock_path.rmdir()

    # POSIX dir_fd path: status=="error" on an already-detached dir_fd returns "absent".
    if ml._PINNED_DIR_HANDLES:
        h2 = acquire_mkdir_lock(lock_path, timeout=0.5)
        real_read = ml._read_lock_info_fd

        def detach_and_error(
            _dir_fd: int, *, raise_on_error: bool = False
        ) -> tuple[str, dict[str, object] | None, str]:
            _ = raise_on_error
            monkeypatch.setattr(ml, "_read_lock_info_fd", real_read)
            assert h2.release() is True
            return "error", None, "simulated EIO on detached fd"

        monkeypatch.setattr(ml, "_read_lock_info_fd", detach_and_error)
        assert ml._inspect_lock_path(lock_path).kind == "absent"


@pytest.mark.parametrize("reclaim_dead", [True, False])
def test_pruner_preserves_unrelated_dirs_and_independent_live_locks(
    tmp_path: Path, reclaim_dead: bool
) -> None:
    """Pruner never unlinks unrelated sibling dirs or independent live locks."""
    lock_path = tmp_path / "data.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    old_mtime = time.time() - 3600.0

    # 1. Aged sibling .data.lock.stage-report/ AND aged locktmp/stage-report/ containing
    #    lock_info.json + payload.txt -> both survive completely intact.
    report_dir = tmp_path / ".data.lock.stage-report"
    report_dir.mkdir()
    (report_dir / LOCK_INFO_FILE_NAME).write_text('{"note": "user report"}', encoding="utf-8")
    (report_dir / "payload.txt").write_text("precious payload", encoding="utf-8")
    os.utime(report_dir, (old_mtime, old_mtime))

    # 2. Aged locktmp/stage-<id>/ with valid v1.0 lock_info.json + extra payload.txt -> both survive.
    gen_with_extra_tok = ml._new_lock_token()
    hex_with_extra = locktmp / f"stage-{gen_with_extra_tok}"
    extra_rec = _dead_owner_record(gen_with_extra_tok, lock_name="data.lock")
    _write_owner_record(hex_with_extra, extra_rec)
    (hex_with_extra / "payload.txt").write_text("keep me", encoding="utf-8")
    os.utime(hex_with_extra, (old_mtime, old_mtime))

    # 3. Aged independent sibling live locks -> ALL survive and release cleanly.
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

    # 4. Empty sidecar rules inside locktmp: empty stale-<id> is skipped; empty stage-<id> and clean-<id> are rmdir'd.
    empty_stale = locktmp / f"stale-{ml._new_lock_token()}"
    empty_stage = locktmp / f"stage-{ml._new_lock_token()}"
    empty_cleanup = locktmp / f"clean-{ml._new_lock_token()}"
    for d in (empty_stale, empty_stage, empty_cleanup):
        d.mkdir()
        os.utime(d, (old_mtime, old_mtime))

    try:
        with mkdir_lock(lock_path, timeout=0.5, reclaim_dead=reclaim_dead):
            rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
            assert rec["lock_name"] == "data.lock"

        # Unrelated directories and both files inside them survived intact.
        assert (report_dir / LOCK_INFO_FILE_NAME).read_text(
            encoding="utf-8"
        ) == '{"note": "user report"}'
        assert (report_dir / "payload.txt").read_text(encoding="utf-8") == "precious payload"
        assert (hex_with_extra / LOCK_INFO_FILE_NAME).is_file()
        assert (hex_with_extra / "payload.txt").read_text(encoding="utf-8") == "keep me"

        # Empty stale-<id> skipped; empty stage-<id> and clean-<id> removed via rmdir.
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
        path: Path, tok: str, *, instance_id: str | None
    ) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok, instance_id=instance_id)
        captured_stages.append((stage, tok))
        if len(captured_stages) == 1:
            old = time.time() - (ml._QUARANTINE_RETENTION_S + 120.0)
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
    assert (first_stage / LOCK_INFO_FILE_NAME).is_file()

    # Simulate an interruption between unlink(lock_info.json) and rmdir() during stage pruning.
    interrupted_cleanup_dirs: list[Path] = []

    def fail_cleanup_rmdir(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> None:
        p = Path(path)
        if p.parent == _locktmp(lock_path) and p.name.startswith("clean-"):
            interrupted_cleanup_dirs.append(p)
            raise OSError(errno.EIO, "simulated crash between unlink and rmdir")
        real_rmdir(path, dir_fd=dir_fd)

    monkeypatch.setattr("os.rmdir", fail_cleanup_rmdir)
    ml._prune_expired_sidecars(
        lock_path, ml._QUARANTINE_RETENTION_S, now_s=time.time(), trust_dead=True, instance_id=None
    )
    monkeypatch.setattr("os.rmdir", real_rmdir)

    # The original stage_dir was atomically detached BEFORE unlink(lock_info.json); only the
    # detached locktmp/clean-<id> dir remains empty on disk.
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
        assert (lock_path / LOCK_INFO_FILE_NAME).is_file()
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == lease1.token
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
    finally:
        assert lease1.release() is True

    # Also verify a timeout=0 paused waiter whose stage was detached raises LockTimeoutError.
    monkeypatch.setattr(ml, "_prepare_stage_dir", real_prepare)
    captured_zero: list[Path] = []

    def detach_zero_stage(
        path: Path, tok: str, *, instance_id: str | None
    ) -> tuple[Path, os.stat_result]:
        stage, st = real_prepare(path, tok, instance_id=instance_id)
        captured_zero.append(stage)
        old = time.time() - (ml._QUARANTINE_RETENTION_S + 120.0)
        os.utime(stage, (old, old))
        ml._prune_expired_sidecars(
            lock_path,
            ml._QUARANTINE_RETENTION_S,
            now_s=time.time(),
            trust_dead=True,
            instance_id=None,
        )
        return stage, st

    monkeypatch.setattr(ml, "_prepare_stage_dir", detach_zero_stage)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert not lock_path.exists()
    assert len(captured_zero) == 1 and not captured_zero[0].exists()


def test_reclaim_hazard_pointer_protects_delayed_reclaimer_and_clean_self_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uncontested acquire/release leaves zero sidecars, and reclaim guard blocks premature prune."""
    # 1. Normal acquire + release removes its tombstone and guard immediately, leaving parent clean.
    clean_lock = tmp_path / "clean.lock"
    real_rename = os.rename
    with mkdir_lock(clean_lock, timeout=0.5):
        assert clean_lock.is_dir()
    assert not clean_lock.exists()
    assert list(tmp_path.iterdir()) == []

    # 2. Mixed-timeout schedule:
    #    Waiter A (timeout=600s) pauses right before os.rename(lock_path, tombstone) after
    #    publishing its locktmp/guard-<id> guard and verifying identity.
    #    Waiter B reclaims, acquires, and releases.
    #    Tombstone is aged 400s (> 300s retention).
    #    Waiter C acquires with timeout=0 and runs pruning.
    #    Tombstone MUST survive; resuming A MUST fail cleanly without moving C's live lock;
    #    C MUST retain ownership and C.release() MUST return True.
    lock_path = tmp_path / "c3.lock"
    locktmp = _locktmp(lock_path)
    dead_tok = ml._new_lock_token()
    _write_owner_record(lock_path, _dead_owner_record(dead_tok, lock_name="c3.lock"))
    tombstone = locktmp / f"stale-{dead_tok}"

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

    # Waiter A's live hazard pointer guard is visible on disk inside .c3.lock.locktmp/.
    live_guards = list(locktmp.glob("guard-*"))
    assert len(live_guards) == 1

    # Waiter B reclaims dead lock, acquires, and cleanly releases.
    lease_b = acquire_mkdir_lock(lock_path, timeout=5.0, poll_interval=0.01)
    assert (tombstone / LOCK_INFO_FILE_NAME).is_file()
    assert lease_b.release() is True

    # Simulate 400s elapsed time on tombstone (> ml._QUARANTINE_RETENTION_S = 300s).
    aged = time.time() - 400.0
    os.utime(tombstone, (aged, aged))

    # Waiter C acquires with timeout=0 (300s prune threshold).
    lease_c = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        # Tombstone MUST NOT have been pruned while A's reclaim guard is active!
        assert (tombstone / LOCK_INFO_FILE_NAME).is_file()
        assert len(list(locktmp.glob("guard-*"))) == 1

        # Resume Waiter A: its stale rename MUST fail atomically against tombstone.
        a_resume.set()
        assert a_rename_failed.wait(timeout=5.0)

        # Waiter C MUST still own lock_path, and A MUST NOT have acquired concurrently.
        assert a_result == []
        assert lock_path.is_dir()
        rec_c = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec_c["token"] == lease_c.token
        assert lease_c.release() is True
    finally:
        a_resume.set()
        ta.join(timeout=5.0)
        monkeypatch.setattr("os.rename", real_rename)

    assert not ta.is_alive()
    assert len(a_result) == 1 and a_result[0].startswith("acquired:")
    assert list(locktmp.glob("guard-*")) == []

    # 3. Once Waiter A has finished (no active guard), Waiter D prunes the aged tombstone cleanly!
    with mkdir_lock(lock_path, timeout=0.0):
        assert not tombstone.exists()
        assert not locktmp.exists()
    assert list(tmp_path.iterdir()) == []

    # 4. A guard-* owned by a proven-dead local PID is cleaned up and unblocks pruning.
    locktmp.mkdir()
    dead_guard_tok = ml._new_lock_token()
    dead_tomb = locktmp / f"stale-{dead_guard_tok}"
    _write_owner_record(dead_tomb, _dead_owner_record(dead_guard_tok, lock_name="c3.lock"))
    os.utime(dead_tomb, (aged, aged))
    dead_guard = locktmp / f"guard-{ml._new_lock_token()}"
    dead_guard_payload = _dead_guard_record(dead_guard_tok, lock_name="c3.lock")
    dead_guard.write_text(json.dumps(dead_guard_payload), encoding="utf-8")
    with mkdir_lock(lock_path, timeout=0.0):
        assert not dead_guard.exists()
        assert not dead_tomb.exists()
        assert not locktmp.exists()

    # 5. Remote-host guard and corrupt guard both fail closed: left intact and block pruning.
    locktmp.mkdir()
    remote_tok = ml._new_lock_token()
    remote_tomb = locktmp / f"stale-{remote_tok}"
    _write_owner_record(remote_tomb, _dead_owner_record(remote_tok, lock_name="c3.lock"))
    os.utime(remote_tomb, (aged, aged))
    remote_guard = locktmp / f"guard-{ml._new_lock_token()}"
    remote_payload = _dead_guard_record(
        remote_tok,
        lock_name="c3.lock",
        owner_overrides={"host": "remote-node.example"},
    )
    remote_guard.write_text(json.dumps(remote_payload), encoding="utf-8")
    with mkdir_lock(lock_path, timeout=0.0):
        assert remote_guard.is_file()
        assert remote_tomb.is_dir()
    remote_guard.unlink()

    corrupt_guard = locktmp / f"guard-{ml._new_lock_token()}"
    corrupt_guard.write_text("{not-valid-json", encoding="utf-8")
    with mkdir_lock(lock_path, timeout=0.0):
        assert corrupt_guard.is_file()
        assert remote_tomb.is_dir()
    # Because corrupt_guard was present during release, fail-closed release retained its tombstone.
    retained_tombs = [p for p in locktmp.glob("stale-*") if p != remote_tomb]
    assert len(retained_tombs) == 1
    corrupt_guard.unlink()
    with mkdir_lock(lock_path, timeout=0.0):
        assert not remote_tomb.exists()
        assert retained_tombs[0].is_dir()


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
        "instance_id": None,
        "boot_id": "11111111-2222-3333-4444-555555555555",
        "pidns": None,
        "pid": 2147483647,
        "create_time": 1.0,
    }
    assert ml._probe_owner_liveness(owner_obj, instance_id=None) is None
    assert probe_called is False
    assert kill_called is False

    # On non-Linux (e.g. macOS), both pidns=None still proceeds to _probe_local_pid.
    non_linux_probed: list[object] = []

    def _record_probe(pid: object, **_kw: object) -> bool:
        non_linux_probed.append(pid)
        return False

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ml, "_probe_local_pid", _record_probe)
    assert ml._probe_owner_liveness(owner_obj, instance_id=None) is False
    assert non_linux_probed == [2147483647]


def test_interrupt_immediately_after_rename_releases_lock_and_preserves_other_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KeyboardInterrupt immediately after os.rename releases our lock; pre-rename preserves others."""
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
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == other.token
        assert not _locktmp(lock_path).exists()
    finally:
        assert other.release() is True


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX named pipes only")
def test_fifo_owner_file_respects_zero_timeout_without_blocking(tmp_path: Path) -> None:
    """Named pipe at lock_path/lock_info.json fails fast under timeout=0 without blocking."""
    mkfifo: Callable[[Path], None] | None = getattr(os, "mkfifo", None)
    if mkfifo is None:
        pytest.skip("POSIX named pipes only")
    lock_path = tmp_path / "fifo.lock"
    lock_path.mkdir()
    fifo_path = lock_path / LOCK_INFO_FILE_NAME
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
        "    raise AssertionError('expected LockTimeoutError on FIFO lock_info.json')\n"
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

    # Also verify a FIFO masquerading as a guard-* inside locktmp does not block pruning.
    fifo_locktmp = _locktmp(lock_path)
    fifo_locktmp.mkdir()
    fifo_guard = fifo_locktmp / f"guard-{ml._new_lock_token()}"
    mkfifo(fifo_guard)
    stale_tok = ml._new_lock_token()
    stale_dir = fifo_locktmp / f"stale-{stale_tok}"
    _write_owner_record(stale_dir, _dead_owner_record(stale_tok, lock_name="fifo.lock"))
    old = time.time() - (ml._QUARANTINE_RETENTION_S + 120.0)
    os.utime(stale_dir, (old, old))
    t0 = time.monotonic()
    ml._prune_expired_sidecars(
        lock_path, ml._QUARANTINE_RETENTION_S, now_s=time.time(), trust_dead=True, instance_id=None
    )
    assert (time.monotonic() - t0) < 1.5
    assert stat.S_ISFIFO(os.lstat(fifo_guard).st_mode)
    # Fail closed: unreadable/non-regular FIFO guard blocks stale pruning.
    assert stale_dir.is_dir()


def test_relative_lock_path_anchored_across_chdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Relative lock paths anchor at acquisition without resolving final symlinks."""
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


def test_concurrent_orphaned_stale_pruners_guarded_by_reclaim_hazard_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit fix 1: locktmp/stale-<T> pruning publishes a reclaim guard so concurrent pruners cannot race."""
    lock_path = tmp_path / "orphan.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    tok = ml._new_lock_token()
    stale_path = locktmp / f"stale-{tok}"
    aged = time.time() - (ml._QUARANTINE_RETENTION_S + 120.0)

    # Part A: P2 publishes its guard-* inside locktmp and pauses right before detaching stale-<T>.
    # A concurrent pruner P1 (and a timeout=0 acquirer) MUST see P2's guard and leave stale-<T>
    # untouched so no reclaimer can recreate a fresh stale-<T> underneath P2's paused rename.
    _write_owner_record(lock_path, _dead_owner_record(tok, lock_name="orphan.lock"))
    _write_owner_record(stale_path, _dead_owner_record(tok, lock_name="orphan.lock"))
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
            ml._prune_expired_sidecars(
                lock_path,
                ml._QUARANTINE_RETENTION_S,
                now_s=time.time(),
                trust_dead=True,
                instance_id=None,
            )
        except BaseException as exc:
            p2_errors.append(exc)

    monkeypatch.setattr("os.rename", pause_p2_rename)
    t_p2 = threading.Thread(target=run_p2)
    t_p2.start()
    try:
        assert p2_paused.wait(timeout=5.0)
        # P2 holds an active guard-* on disk inside locktmp while poised at os.rename.
        assert len(list(locktmp.glob("guard-*"))) == 1

        # Concurrent pruner P1 and timeout=0 acquirer MUST NOT prune stale-<T> while P2's guard exists.
        ml._prune_expired_sidecars(
            lock_path,
            ml._QUARANTINE_RETENTION_S,
            now_s=time.time(),
            trust_dead=True,
            instance_id=None,
        )
        assert (stale_path / LOCK_INFO_FILE_NAME).is_file()
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert (stale_path / LOCK_INFO_FILE_NAME).is_file()

        p2_resume.set()
        t_p2.join(timeout=5.0)
    finally:
        p2_resume.set()
        t_p2.join(timeout=5.0)
        monkeypatch.setattr("os.rename", real_rename)

    assert not t_p2.is_alive()
    assert not p2_errors
    assert not stale_path.exists()
    assert not locktmp.exists()

    # After P2 finishes, a waiter cleanly quarantines dead lock_path -> fresh stale-<T> and acquires.
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    try:
        assert (stale_path / LOCK_INFO_FILE_NAME).is_file()
    finally:
        assert lease.release() is True

    # Part B: P2 scans expired stale-<T> and pauses BEFORE publishing its guard; meanwhile P1
    # prunes the old stale-<T> and R3 quarantines dead lock_path -> a NEW fresh stale-<T>.
    # When P2 resumes, it MUST NOT remove R3's newly recreated stale-<T>.
    _write_owner_record(lock_path, _dead_owner_record(tok, lock_name="orphan.lock"))
    os.utime(stale_path, (aged, aged))

    real_publish = ml._publish_reclaim_guard
    b_paused = threading.Event()
    b_resume = threading.Event()
    b_tid: list[int | None] = [None]
    b_errors: list[BaseException] = []

    def pause_before_publish(
        lp: Path, target_tok: str, *, instance_id: str | None, raise_on_error: bool = False
    ) -> Path | None:
        if lp == lock_path and target_tok == tok and threading.get_ident() == b_tid[0]:
            b_paused.set()
            assert b_resume.wait(timeout=5.0)
        return real_publish(lp, target_tok, instance_id=instance_id, raise_on_error=raise_on_error)

    def run_p2_b() -> None:
        b_tid[0] = threading.get_ident()
        try:
            ml._prune_expired_sidecars(
                lock_path,
                ml._QUARANTINE_RETENTION_S,
                now_s=time.time(),
                trust_dead=True,
                instance_id=None,
            )
        except BaseException as exc:
            b_errors.append(exc)

    monkeypatch.setattr(ml, "_publish_reclaim_guard", pause_before_publish)
    t_b = threading.Thread(target=run_p2_b)
    t_b.start()
    try:
        assert b_paused.wait(timeout=5.0)
        # P1 prunes the old expired stale-<T> and R3 quarantines dead lock_path -> fresh stale-<T>.
        ml._prune_expired_sidecars(
            lock_path,
            ml._QUARANTINE_RETENTION_S,
            now_s=time.time(),
            trust_dead=True,
            instance_id=None,
        )
        assert not stale_path.exists()
        snap = ml._inspect_lock_path(lock_path)
        assert ml._quarantine_dead_lock(lock_path, snap, instance_id=None) == "quarantined"
        fresh_ino = os.lstat(stale_path).st_ino

        # Resume P2: fresh mtime check inside _prune_verified_sidecar_dir preserves R3's new stale-<T>.
        b_resume.set()
        t_b.join(timeout=5.0)
        assert not t_b.is_alive()
        assert not b_errors
        assert (stale_path / LOCK_INFO_FILE_NAME).is_file()
        assert os.lstat(stale_path).st_ino == fresh_ino
    finally:
        b_resume.set()
        t_b.join(timeout=5.0)
        monkeypatch.setattr(ml, "_publish_reclaim_guard", real_publish)


def test_non_self_release_propagates_oserror_and_retries_windows_utime_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit fix 2: release_mkdir_lock propagates OSError on unwritable parent and retries Windows utime PermissionError."""
    # 1a. POSIX read-only parent (chmod 0o555) propagates OSError and leaves lock_path intact.
    geteuid = getattr(os, "geteuid", None)
    if sys.platform != "win32" and (geteuid is None or geteuid() != 0):
        ro_parent = tmp_path / "ro_parent"
        ro_lock = ro_parent / "ro.lock"
        _write_owner_record(ro_lock, _dead_owner_record(_tok("ro-parent-tok")))
        ro_parent.chmod(0o555)
        try:
            with pytest.raises(OSError):
                _operator_release(ro_lock)
            assert (ro_lock / LOCK_INFO_FILE_NAME).is_file()
        finally:
            ro_parent.chmod(0o755)
        assert _operator_release(ro_lock) is True
        assert not ro_lock.exists()

    # 1b. Cross-platform EROFS / ENOSPC during guard publication raises OSError and preserves lock.
    lock_path = tmp_path / "erofs.lock"
    _write_owner_record(lock_path, _dead_owner_record(_tok("erofs-tok")))
    real_open = os.open

    def fail_guard_open(
        path: os.PathLike[str] | str,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        p = Path(path)
        if p.parent == _locktmp(lock_path) and p.name.startswith("clean-"):
            raise OSError(errno.EROFS, "Read-only file system")
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr("os.open", fail_guard_open)
    with pytest.raises(OSError) as exc_info:
        _operator_release(lock_path)
    monkeypatch.setattr("os.open", real_open)
    assert exc_info.value.errno == errno.EROFS
    assert (lock_path / LOCK_INFO_FILE_NAME).is_file()
    assert not _locktmp(lock_path).exists()
    assert _operator_release(lock_path) is True

    # 2. Windows transient PermissionError in _refresh_verified_dead_dir_mtime retries and succeeds
    #    in both release_mkdir_lock and _quarantine_dead_lock.
    real_utime = os.utime
    utime_failures = [0]

    def flaky_utime(path: Any, times: Any = None, **kwargs: Any) -> None:
        if utime_failures[0] < 2:
            utime_failures[0] += 1
            raise PermissionError("simulated transient WinError 32 on utime")
        real_utime(path, times, **kwargs)

    win_lock = tmp_path / "win_utime.lock"
    _write_owner_record(win_lock, _dead_owner_record(_tok("win-utime-rel")))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("os.utime", flaky_utime)
    assert _operator_release(win_lock) is True
    assert utime_failures[0] == 2
    assert not win_lock.exists()
    assert not _locktmp(win_lock).exists()

    utime_failures[0] = 0
    _write_owner_record(win_lock, _dead_owner_record(_tok("win-utime-q")))
    snap = ml._inspect_lock_path(win_lock)
    assert ml._quarantine_dead_lock(win_lock, snap, instance_id=None) == "quarantined"
    assert utime_failures[0] == 2
    assert (_locktmp(win_lock) / f"stale-{_tok('win-utime-q')}" / LOCK_INFO_FILE_NAME).is_file()
    assert list(_locktmp(win_lock).glob("guard-*")) == []

    # 3. Persistent Windows PermissionError on utime past deadline raises from release_mkdir_lock
    #    while preserving lock_path and cleaning up its guard.
    def always_fail_utime(_path: Any, _times: Any = None, **_kwargs: Any) -> None:
        raise PermissionError("persistent WinError 32 on utime")

    _write_owner_record(win_lock, _dead_owner_record(_tok("win-utime-persist")))
    monkeypatch.setattr(ml, "_WIN_RETRY_S", 0.03)
    monkeypatch.setattr("os.utime", always_fail_utime)
    with pytest.raises(PermissionError, match="persistent WinError 32"):
        _operator_release(win_lock)
    monkeypatch.setattr("os.utime", real_utime)
    assert (win_lock / LOCK_INFO_FILE_NAME).is_file()
    assert list(_locktmp(win_lock).glob("guard-*")) == []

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
            ml._remove_flat_dir(det)
            h2_box.append(acquire_mkdir_lock(win_lock, timeout=0.5))
            raise PermissionError("simulated WinError 32 during concurrent swap")
        real_utime(path, times, **kwargs)

    monkeypatch.setattr(ml, "_WIN_RETRY_S", 1.0)
    monkeypatch.setattr("os.utime", swap_on_first_utime)
    assert release_mkdir_lock(win_lock, token=_tok("win-utime-persist")) is False
    monkeypatch.setattr("os.utime", real_utime)
    assert len(h2_box) == 1
    assert (
        json.loads((win_lock / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))["token"]
        == h2_box[0].token
    )
    assert h2_box[0].release() is True


def _spawn_exited_lock_holder(lock_path: Path) -> tuple[str, int, int]:
    """Acquire `lock_path` in a child subprocess that exits without releasing, returning (token, dev, ino)."""
    script = (
        "import json, sys\n"
        "from strif import acquire_mkdir_lock\n"
        "lease = acquire_mkdir_lock(sys.argv[1], timeout=5.0)\n"
        "print(json.dumps({'token': lease.token, 'dev': lease.dev, 'ino': lease.ino}), flush=True)\n"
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
    """Delayed owner release paused before rename cannot remove a successor after subprocess release."""
    lock_path = tmp_path / "d1.lock"
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    assert h1.token is not None and h1.dev is not None and h1.ino is not None
    tombstone = _locktmp(lock_path) / f"stale-{h1.token}"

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
        if (
            Path(src) == lock_path
            and Path(dst) == tombstone
            and threading.get_ident() == owner_tid[0]
        ):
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
        # Owner's guard is visible inside locktmp while paused before os.rename.
        assert len(list(_locktmp(lock_path).glob("guard-*"))) == 1

        # A real subprocess releases the exact same handle (path, token, dev, ino).
        sub_script = (
            "import sys\n"
            "from pathlib import Path\n"
            "from strif.mkdir_locking import _release_checked\n"
            "ok = _release_checked(\n"
            "    Path(sys.argv[1]),\n"
            "    token=sys.argv[2],\n"
            "    expected_dev=int(sys.argv[3]),\n"
            "    expected_ino=int(sys.argv[4]),\n"
            "    instance_id=None,\n"
            ")\n"
            "assert ok is True, f'expected True, got {ok}'\n"
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                sub_script,
                str(lock_path),
                h1.token,
                str(h1.dev),
                str(h1.ino),
            ],
            env=_subproc_env(),
            capture_output=True,
            text=True,
            timeout=15.0,
        )
        assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
        # Subprocess saw owner's active guard and MUST have retained stale-<h1.token>.
        assert (tombstone / LOCK_INFO_FILE_NAME).is_file()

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
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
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


def test_mixed_case_reclaim_guard_protects_tombstone_and_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mixed-case path spellings share locktmp and guard by target_token."""
    # Part A (all platforms): guard inside locktmp with uppercase lock_name blocks pruning by target_token.
    lo_path = tmp_path / "cross_case.lock"
    lo_locktmp = _locktmp(lo_path)
    lo_locktmp.mkdir()
    tok_a = ml._new_lock_token()
    stale_a = lo_locktmp / f"stale-{tok_a}"
    _write_owner_record(stale_a, _dead_owner_record(tok_a, lock_name="cross_case.lock"))
    aged = time.time() - 400.0
    os.utime(stale_a, (aged, aged))

    live_ct, live_ticks = ml._process_identity_times(os.getpid())
    mixed_guard = lo_locktmp / f"guard-{ml._new_lock_token()}"
    mixed_guard.write_text(
        json.dumps(
            {
                "format": LOCK_FORMAT_VERSION,
                "kind": "reclaim_guard",
                "lock_name": "CROSS_CASE.LOCK",
                "target_token": tok_a,
                "owner": {
                    "host": platform.node(),
                    "boot_id": ml._local_boot_id(),
                    "pidns": ml._local_pidns(),
                    "timens": ml._local_timens(),
                    "machine_id": ml._local_machine_id(),
                    "instance_id": None,
                    "pid": os.getpid(),
                    "create_time": live_ct,
                    "start_ticks": live_ticks,
                },
            }
        ),
        encoding="utf-8",
    )
    block_all, blocked = ml._scan_reclaim_guards(lo_path, trust_dead=False, instance_id=None)
    assert block_all is False
    assert tok_a in blocked
    ml._prune_expired_sidecars(
        lo_path, ml._QUARANTINE_RETENTION_S, now_s=time.time(), trust_dead=True, instance_id=None
    )
    assert (stale_a / LOCK_INFO_FILE_NAME).is_file()
    mixed_guard.unlink()
    ml._prune_expired_sidecars(
        lo_path, ml._QUARANTINE_RETENTION_S, now_s=time.time(), trust_dead=True, instance_id=None
    )
    assert not stale_a.exists()
    assert not lo_locktmp.exists()

    # Part B (case-insensitive volumes such as macOS APFS and Windows NTFS):
    # Mixed-case schedule (record.lock vs RECORD.LOCK).
    probe_lo = tmp_path / "case_probe_lo"
    probe_lo.write_text("x", encoding="utf-8")
    is_case_insensitive = (tmp_path / "CASE_PROBE_LO").exists()
    probe_lo.unlink()
    if not is_case_insensitive:
        return

    lower_lock = tmp_path / "record.lock"
    upper_lock = tmp_path / "RECORD.LOCK"
    dead_tok, _dev, _ino = _spawn_exited_lock_holder(lower_lock)
    tomb_lo = _locktmp(lower_lock) / f"stale-{dead_tok}"
    tomb_up = _locktmp(upper_lock) / f"stale-{dead_tok}"

    real_rename = os.rename
    a_tid: list[int | None] = [None]
    a_paused = threading.Event()
    a_resume = threading.Event()
    a_rename_failed = threading.Event()
    a_results: list[str] = []

    def pause_a_upper_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if threading.get_ident() == a_tid[0] and Path(src) == upper_lock and Path(dst) == tomb_up:
            a_paused.set()
            assert a_resume.wait(timeout=10.0)
            try:
                real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            except OSError:
                a_rename_failed.set()
                raise
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def run_waiter_a() -> None:
        a_tid[0] = threading.get_ident()
        try:
            lease_a = acquire_mkdir_lock(upper_lock, timeout=600.0, poll_interval=0.01)
            a_results.append(f"acquired:{lease_a.token}")
            assert lease_a.release() is True
        except BaseException as exc:
            a_results.append(f"error:{type(exc).__name__}:{exc}")

    monkeypatch.setattr("os.rename", pause_a_upper_rename)
    ta = threading.Thread(target=run_waiter_a)
    ta.start()
    lease_c: MkdirLock | None = None
    try:
        assert a_paused.wait(timeout=5.0)
        assert len(list(_locktmp(lower_lock).glob("guard-*"))) == 1

        # Waiter B uses lowercase record.lock: reclaims, acquires, and releases.
        lease_b = acquire_mkdir_lock(lower_lock, timeout=5.0, poll_interval=0.01)
        assert (tomb_lo / LOCK_INFO_FILE_NAME).is_file()
        assert lease_b.release() is True

        # Age tombstone by 400s (> 300s retention).
        os.utime(tomb_lo, (aged, aged))

        # Waiter C acquires lowercase record.lock with timeout=0: MUST see A's guard and keep tombstone!
        lease_c = acquire_mkdir_lock(lower_lock, timeout=0.0)
        assert (tomb_lo / LOCK_INFO_FILE_NAME).is_file()
        assert len(list(_locktmp(lower_lock).glob("guard-*"))) == 1

        # Resume Waiter A: stale rename MUST collide on tombstone and NOT enter concurrently!
        a_resume.set()
        assert a_rename_failed.wait(timeout=5.0)
        assert a_results == []
        assert lower_lock.is_dir()
        rec_c = json.loads((lower_lock / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec_c["token"] == lease_c.token
        assert lease_c.release() is True
        lease_c = None
    finally:
        a_resume.set()
        ta.join(timeout=5.0)
        monkeypatch.setattr("os.rename", real_rename)
        if lease_c is not None:
            lease_c.release()

    assert not ta.is_alive()
    assert len(a_results) == 1 and a_results[0].startswith("acquired:")
    with mkdir_lock(lower_lock, timeout=0.0):
        assert not tomb_lo.exists()
        assert not _locktmp(lower_lock).exists()


def test_estale_on_guard_open_fstat_or_read_fails_closed_and_protects_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ESTALE on guard open, fstat, read, or locktmp list fails closed (never absent)."""
    lock_path = tmp_path / "d3.lock"
    locktmp = _locktmp(lock_path)
    dead_tok = ml._new_lock_token()
    _write_owner_record(lock_path, _dead_owner_record(dead_tok, lock_name="d3.lock"))
    tombstone = locktmp / f"stale-{dead_tok}"

    real_rename = os.rename
    real_open = os.open
    real_read = os.read
    real_fstat = os.fstat

    # 1. Delayed-waiter schedule with injected ESTALE on BOTH guard scans in _prune_expired_sidecars!
    a_tid: list[int | None] = [None]
    a_paused = threading.Event()
    a_resume = threading.Event()
    a_rename_failed = threading.Event()
    a_results: list[str] = []

    def pause_a_rename(
        src: os.PathLike[str] | str,
        dst: os.PathLike[str] | str,
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
    ) -> None:
        if Path(src) == lock_path and Path(dst) == tombstone and threading.get_ident() == a_tid[0]:
            a_paused.set()
            assert a_resume.wait(timeout=10.0)
            try:
                real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            except OSError:
                a_rename_failed.set()
                raise
        real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    def run_a() -> None:
        a_tid[0] = threading.get_ident()
        try:
            lease_a = acquire_mkdir_lock(lock_path, timeout=600.0, poll_interval=0.01)
            a_results.append(f"acquired:{lease_a.token}")
            assert lease_a.release() is True
        except BaseException as exc:
            a_results.append(f"error:{type(exc).__name__}:{exc}")

    monkeypatch.setattr("os.rename", pause_a_rename)
    ta = threading.Thread(target=run_a)
    ta.start()
    lease_c: MkdirLock | None = None
    try:
        assert a_paused.wait(timeout=5.0)
        a_guards = list(locktmp.glob("guard-*"))
        assert len(a_guards) == 1
        a_guard = a_guards[0]

        lease_b = acquire_mkdir_lock(lock_path, timeout=5.0, poll_interval=0.01)
        assert (tombstone / LOCK_INFO_FILE_NAME).is_file()
        assert lease_b.release() is True

        aged = time.time() - 400.0
        os.utime(tombstone, (aged, aged))

        # Inject ESTALE whenever C opens A's live guard (blocking ALL scans during C's prune).
        estale_hits = [0]
        if ml._PINNED_DIR_HANDLES:

            def estale_open(
                path: os.PathLike[str] | str,
                flags: int,
                mode: int = 0o777,
                *,
                dir_fd: int | None = None,
            ) -> int:
                if Path(path) == a_guard:
                    estale_hits[0] += 1
                    raise OSError(errno.ESTALE, "Stale file handle")
                return real_open(path, flags, mode, dir_fd=dir_fd)

            monkeypatch.setattr("os.open", estale_open)
        else:
            real_path_open: Callable[..., Any] = Path.open

            def estale_path_open(self: Path, *args: Any, **kwargs: Any) -> Any:
                if self == a_guard:
                    estale_hits[0] += 1
                    raise OSError(errno.ESTALE, "Stale file handle")
                return real_path_open(self, *args, **kwargs)

            monkeypatch.setattr(Path, "open", estale_path_open)

        lease_c = acquire_mkdir_lock(lock_path, timeout=0.0)
        assert estale_hits[0] >= 1
        # Tombstone MUST survive under ESTALE on guard open!
        assert (tombstone / LOCK_INFO_FILE_NAME).is_file()

        # Also test ESTALE on os.read and os.fstat directly against A's live guard (POSIX).
        if ml._PINNED_DIR_HANDLES:
            monkeypatch.setattr("os.open", real_open)

            def estale_read(_fd: int, _n: int) -> bytes:
                raise OSError(errno.ESTALE, "Stale file handle on read")

            monkeypatch.setattr("os.read", estale_read)
            assert ml._read_reclaim_guard_file(a_guard) == ("unreadable", None)
            block_all_r, _ = ml._scan_reclaim_guards(lock_path, trust_dead=False, instance_id=None)
            assert block_all_r is True
            monkeypatch.setattr("os.read", real_read)

            def estale_fstat(_fd: int) -> os.stat_result:
                raise OSError(errno.ESTALE, "Stale file handle on fstat")

            monkeypatch.setattr("os.fstat", estale_fstat)
            assert ml._read_reclaim_guard_file(a_guard) == ("unreadable", None)
            monkeypatch.setattr("os.fstat", real_fstat)

        # Resume A: MUST fail atomically against tombstone, leaving C as sole holder!
        a_resume.set()
        assert a_rename_failed.wait(timeout=5.0)
        assert a_results == []
        assert lock_path.is_dir()
        rec_c = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec_c["token"] == lease_c.token
        monkeypatch.setattr("os.open", real_open)
        assert lease_c.release() is True
        lease_c = None
    finally:
        a_resume.set()
        ta.join(timeout=5.0)
        monkeypatch.setattr("os.open", real_open)
        monkeypatch.setattr("os.read", real_read)
        monkeypatch.setattr("os.fstat", real_fstat)
        monkeypatch.setattr("os.rename", real_rename)
        if lease_c is not None:
            lease_c.release()

    assert not ta.is_alive()
    assert len(a_results) == 1 and a_results[0].startswith("acquired:")

    # 2. Windows fallback ESTALE on lstat / Path.open + ESTALE listing locktmp itself -> fail closed.
    locktmp.mkdir(exist_ok=True)
    g2 = locktmp / f"guard-{ml._new_lock_token()}"
    g2.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(ml, "_PINNED_DIR_HANDLES", False)
    real_lstat = os.lstat

    def estale_lstat(path: os.PathLike[str] | str, *, dir_fd: int | None = None) -> os.stat_result:
        if Path(path) == g2:
            raise OSError(errno.ESTALE, "Stale file handle on lstat")
        return real_lstat(path, dir_fd=dir_fd)

    monkeypatch.setattr("os.lstat", estale_lstat)
    assert ml._read_reclaim_guard_file(g2) == ("unreadable", None)
    assert ml._scan_reclaim_guards(lock_path, trust_dead=False, instance_id=None)[0] is True
    monkeypatch.setattr("os.lstat", real_lstat)

    def estale_locktmp_lstat(
        path: os.PathLike[str] | str, *, dir_fd: int | None = None
    ) -> os.stat_result:
        if Path(path) == locktmp:
            raise OSError(errno.ESTALE, "Stale locktmp handle")
        return real_lstat(path, dir_fd=dir_fd)

    monkeypatch.setattr("os.lstat", estale_locktmp_lstat)
    assert ml._scan_reclaim_guards(lock_path, trust_dead=False, instance_id=None)[0] is True


def test_locktmp_name_max_component_boundary(tmp_path: Path) -> None:
    """.<name>.locktmp adds only 9 bytes; 245/246-byte names work end-to-end, 247 fails at acquire."""
    # All internal sidecar entry names inside locktmp are fixed <= 70 bytes regardless of lock name.
    sample_tok = ml._new_lock_token()
    for prefix in ("stage-", "stale-", "clean-", "guard-"):
        assert len((prefix + sample_tok).encode("utf-8")) <= 70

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
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == other.token
        assert not _locktmp(lock_path).exists()
    finally:
        assert other.release() is True


@pytest.mark.parametrize("reclaim_dead", [False, True])
def test_pruner_preserves_records_missing_lock_name_or_unrelated_entries(
    tmp_path: Path, reclaim_dead: bool
) -> None:
    """Pruner and cleanup re-verification never delete records missing lock_name or non-matching names."""
    lock_path = tmp_path / "data.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    old_mtime = time.time() - 3600.0

    # 1. Sibling: .data.lock.stale-report/ with lock_info.json missing lock_name -> intact.
    sibling_report = tmp_path / ".data.lock.stale-report"
    sibling_payload: dict[str, object] = {
        "format": LOCK_FORMAT_VERSION,
        "token": "report",
        "owner": {"host": "local", "pid": os.getpid()},
    }
    _write_owner_record(sibling_report, sibling_payload)
    os.utime(sibling_report, (old_mtime, old_mtime))

    # 2. Non-generated name inside locktmp: stale-report/ missing lock_name -> intact.
    inner_report = locktmp / "stale-report"
    _write_owner_record(inner_report, sibling_payload)
    os.utime(inner_report, (old_mtime, old_mtime))

    # 3. Generated timestamped base36 stale-<id>/ inside locktmp STILL missing lock_name -> intact!
    missing_name_tok = ml._new_lock_token()
    missing_name_stale = locktmp / f"stale-{missing_name_tok}"
    _write_owner_record(
        missing_name_stale,
        {
            "format": LOCK_FORMAT_VERSION,
            "token": missing_name_tok,
            "owner": {"host": "local", "pid": os.getpid()},
        },
    )
    os.utime(missing_name_stale, (old_mtime, old_mtime))

    # 4. Generated stale-<id>/ with mismatched lock_name -> intact!
    wrong_name_tok = ml._new_lock_token()
    wrong_name_stale = locktmp / f"stale-{wrong_name_tok}"
    _write_owner_record(
        wrong_name_stale,
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "other.lock",
            "token": wrong_name_tok,
            "owner": {"host": "local", "pid": os.getpid()},
        },
    )
    os.utime(wrong_name_stale, (old_mtime, old_mtime))

    with mkdir_lock(lock_path, timeout=0.5, reclaim_dead=reclaim_dead):
        assert lock_path.is_dir()

    for preserved in (sibling_report, inner_report, missing_name_stale, wrong_name_stale):
        assert preserved.is_dir()
        assert (preserved / LOCK_INFO_FILE_NAME).is_file()

    # 5. Cleanup re-verification (_remove_verified_cleanup_dir) applies the exact same rule.
    clean_missing_tok = ml._new_lock_token()
    clean_missing = locktmp / f"clean-{clean_missing_tok}"
    _write_owner_record(
        clean_missing,
        {
            "format": LOCK_FORMAT_VERSION,
            "token": clean_missing_tok,
            "owner": {"host": "local", "pid": os.getpid()},
        },
    )
    assert (
        ml._remove_verified_cleanup_dir(
            clean_missing, lock_path, locktmp, suffix_token=clean_missing_tok
        )
        is False
    )
    assert (clean_missing / LOCK_INFO_FILE_NAME).is_file()


def test_repeated_estale_during_mtime_refresh_respects_zero_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ESTALE in _refresh_verified_dead_dir_mtime never returns 'absent' or bypasses timeout=0."""
    lock_path = tmp_path / "e1.lock"
    orig_tok, _dev, _ino = _spawn_exited_lock_holder(lock_path)

    # 1. Inject ESTALE on directory reopen inside _refresh_verified_dead_dir_mtime.
    real_refresh = ml._refresh_verified_dead_dir_mtime
    real_open = os.open
    real_lstat = os.lstat
    refresh_calls = [0]

    def estale_on_reopen_refresh(
        lp: Path, cur_insp: _LockInspection, *, raise_on_error: bool = False
    ) -> str:
        refresh_calls[0] += 1
        assert refresh_calls[0] <= 3, f"timeout=0 spun for {refresh_calls[0]} refresh calls!"
        if ml._PINNED_DIR_HANDLES:

            def fail_open(
                path: os.PathLike[str] | str,
                flags: int,
                mode: int = 0o777,
                *,
                dir_fd: int | None = None,
            ) -> int:
                if Path(path) == lock_path:
                    raise OSError(errno.ESTALE, "Stale file handle on refresh reopen")
                return real_open(path, flags, mode, dir_fd=dir_fd)

            monkeypatch.setattr("os.open", fail_open)
            try:
                return str(real_refresh(lp, cur_insp, raise_on_error=raise_on_error))
            finally:
                monkeypatch.setattr("os.open", real_open)

        def fail_lstat(
            path: os.PathLike[str] | str, *, dir_fd: int | None = None
        ) -> os.stat_result:
            if Path(path) == lock_path:
                raise OSError(errno.ESTALE, "Stale file handle on refresh lstat")
            return real_lstat(path, dir_fd=dir_fd)

        monkeypatch.setattr("os.lstat", fail_lstat)
        try:
            return str(real_refresh(lp, cur_insp, raise_on_error=raise_on_error))
        finally:
            monkeypatch.setattr("os.lstat", real_lstat)

    monkeypatch.setattr(ml, "_refresh_verified_dead_dir_mtime", estale_on_reopen_refresh)
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert 1 <= refresh_calls[0] <= 2
    rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
    assert rec["token"] == orig_tok

    # 2. Direct check: ESTALE during utime returns "failed" (raise_on_error=False) or raises (True), never "absent".
    monkeypatch.setattr(ml, "_refresh_verified_dead_dir_mtime", real_refresh)
    snap = ml._inspect_lock_path(lock_path)
    real_utime = os.utime

    def estale_utime(_path: Any, _times: Any = None, **_kwargs: Any) -> None:
        raise OSError(errno.ESTALE, "Stale file handle on utime")

    monkeypatch.setattr("os.utime", estale_utime)
    assert real_refresh(lock_path, snap, raise_on_error=False) == "failed"
    with pytest.raises(OSError) as exc_info:
        real_refresh(lock_path, snap, raise_on_error=True)
    assert exc_info.value.errno == errno.ESTALE
    monkeypatch.setattr("os.utime", real_utime)
    assert release_mkdir_lock(lock_path, token=orig_tok) is True


def test_release_propagates_eio_from_live_path_check_and_recovers_on_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EIO from os.lstat inside live-path verification propagates instead of returning False."""
    lock_path = tmp_path / "e2.lock"
    tok, _dev, orig_ino = _spawn_exited_lock_holder(lock_path)
    real_lstat = os.lstat

    if ml._PINNED_DIR_HANDLES:
        # Inject one EIO specifically inside _dir_handle_matches_live_path during _refresh_verified_dead_dir_mtime.
        real_match = ml._dir_handle_matches_live_path
        match_calls = [0]

        def fail_live_check_with_eio(
            path: Path, dir_fd: int, fst: os.stat_result, *, raise_on_error: bool = False
        ) -> bool:
            match_calls[0] += 1
            # Call 1 = initial inspect, call 2 = post-guard inspect, call 3 = _refresh_verified_dead_dir_mtime.
            if path == lock_path and match_calls[0] == 3:

                def eio_lstat(
                    p: os.PathLike[str] | str, *, dir_fd: int | None = None
                ) -> os.stat_result:
                    if Path(p) == lock_path:
                        raise OSError(errno.EIO, "simulated EIO on live-path lstat")
                    return real_lstat(p, dir_fd=dir_fd)

                monkeypatch.setattr("os.lstat", eio_lstat)
                try:
                    return bool(real_match(path, dir_fd, fst, raise_on_error=raise_on_error))
                finally:
                    monkeypatch.setattr("os.lstat", real_lstat)
            return bool(real_match(path, dir_fd, fst, raise_on_error=raise_on_error))

        monkeypatch.setattr(ml, "_dir_handle_matches_live_path", fail_live_check_with_eio)
        with pytest.raises(OSError) as exc_info:
            release_mkdir_lock(lock_path, token=tok)
        monkeypatch.setattr(ml, "_dir_handle_matches_live_path", real_match)
        assert exc_info.value.errno == errno.EIO
        assert match_calls[0] == 3
    else:
        # Windows fallback: inject EIO on os.lstat inside _refresh_verified_dead_dir_mtime.
        real_refresh = ml._refresh_verified_dead_dir_mtime

        def fail_win_refresh_lstat(
            lp: Path, cur_insp: _LockInspection, *, raise_on_error: bool = False
        ) -> str:
            def eio_lstat(
                p: os.PathLike[str] | str, *, dir_fd: int | None = None
            ) -> os.stat_result:
                if Path(p) == lock_path:
                    raise OSError(errno.EIO, "simulated EIO on refresh lstat")
                return real_lstat(p, dir_fd=dir_fd)

            monkeypatch.setattr("os.lstat", eio_lstat)
            try:
                return str(real_refresh(lp, cur_insp, raise_on_error=raise_on_error))
            finally:
                monkeypatch.setattr("os.lstat", real_lstat)

        monkeypatch.setattr(ml, "_refresh_verified_dead_dir_mtime", fail_win_refresh_lstat)
        with pytest.raises(OSError) as exc_info:
            release_mkdir_lock(lock_path, token=tok)
        monkeypatch.setattr(ml, "_refresh_verified_dead_dir_mtime", real_refresh)
        assert exc_info.value.errno == errno.EIO

    # Original lock directory, token, and inode remain preserved and guard was cleaned up.
    assert lock_path.is_dir()
    assert os.lstat(lock_path).st_ino == orig_ino
    assert json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))["token"] == tok
    assert not _locktmp(lock_path).exists()

    # Clean retry immediately succeeds and leaves parent clean.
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
    # 1. Minor upgrade mkdir_lock/v1.1 with additive fields interoperates across all operations.
    v11_lock = tmp_path / "v11.lock"
    v11_locktmp = _locktmp(v11_lock)
    v11_locktmp.mkdir()
    v11_tok = ml._new_lock_token()
    v11_owner = _dead_owner_identity()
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
    assert ml._probe_owner_liveness(insp11.owner, instance_id=None) is False

    # Dead v1.1 guard and expired v1.1 stale sidecar are recognized and pruned cleanly.
    aged = time.time() - 400.0
    v11_old_tok = ml._new_lock_token()
    v11_old_stale = v11_locktmp / f"stale-{v11_old_tok}"
    _write_owner_record(v11_old_stale, dict(v11_rec, token=v11_old_tok))
    os.utime(v11_old_stale, (aged, aged))
    v11_dead_guard = v11_locktmp / f"guard-{ml._new_lock_token()}"
    v11_dead_guard.write_text(
        json.dumps(
            {
                "format": "mkdir_lock/v1.1",
                "kind": "reclaim_guard",
                "lock_name": "v11.lock",
                "target_token": v11_old_tok,
                "future_flag": True,
                "owner": v11_owner,
            }
        ),
        encoding="utf-8",
    )

    lease11 = acquire_mkdir_lock(v11_lock, timeout=0.0, reclaim_dead=True)
    try:
        assert (v11_locktmp / f"stale-{v11_tok}" / LOCK_INFO_FILE_NAME).is_file()
        assert not v11_dead_guard.exists()
        assert not v11_old_stale.exists()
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
    _write_owner_record(v20_lock, v20_rec)
    insp20 = ml._inspect_lock_path(v20_lock)
    assert insp20.kind == "unexpected"
    assert "mkdir_lock/v2.0" in insp20.detail
    assert ml._is_compatible_format(v20_rec) is False

    with pytest.raises(LockTimeoutError, match="mkdir_lock/v2.0"):
        acquire_mkdir_lock(v20_lock, timeout=0.0, reclaim_dead=True)
    assert (v20_lock / LOCK_INFO_FILE_NAME).is_file()

    # Incompatible v2.0 guard blocks all stale pruning and is never unlinked (even with dead PID).
    v20_stale = v20_locktmp / f"stale-{v20_tok}"
    _write_owner_record(v20_stale, v20_rec)
    os.utime(v20_stale, (aged, aged))
    v20_stage_tok = ml._new_lock_token()
    v20_stage = v20_locktmp / f"stage-{v20_stage_tok}"
    _write_owner_record(v20_stage, dict(v20_rec, token=v20_stage_tok))
    os.utime(v20_stage, (aged, aged))
    v20_clean = v20_locktmp / f"clean-{ml._new_lock_token()}"
    _write_owner_record(v20_clean, v20_rec)
    os.utime(v20_clean, (aged, aged))
    v20_guard = v20_locktmp / f"guard-{ml._new_lock_token()}"
    v20_guard.write_text(
        json.dumps(
            {
                "format": "mkdir_lock/v2.0",
                "kind": "reclaim_guard",
                "lock_name": "v20.lock",
                "target_token": v20_tok,
                "owner": v20_owner,
            }
        ),
        encoding="utf-8",
    )

    block_all20, _ = ml._scan_reclaim_guards(v20_lock, trust_dead=True, instance_id=None)
    assert block_all20 is True
    assert v20_guard.is_file()

    ml._prune_expired_sidecars(
        v20_lock, ml._QUARANTINE_RETENTION_S, now_s=time.time(), trust_dead=True, instance_id=None
    )
    assert (v20_stale / LOCK_INFO_FILE_NAME).is_file()
    assert (v20_stage / LOCK_INFO_FILE_NAME).is_file()
    assert (v20_clean / LOCK_INFO_FILE_NAME).is_file()
    assert v20_guard.is_file()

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

    # 1. Unlocked -> empty parent; locked -> ONLY lock_path; unlocked again -> empty parent.
    assert list(tmp_path.iterdir()) == []
    h1 = acquire_mkdir_lock(lock_path, timeout=0.5)
    assert h1.token is not None
    assert ml._GENERATED_TOKEN_RE.fullmatch(h1.token) is not None
    assert list(tmp_path.iterdir()) == [lock_path]
    assert not locktmp.exists()
    assert h1.release() is True
    assert list(tmp_path.iterdir()) == []

    # 2. Timestamped base36 tokens sort chronologically across ticks.
    t1 = ml._new_lock_token()
    time.sleep(0.002)
    t2 = ml._new_lock_token()
    assert ml._GENERATED_TOKEN_RE.fullmatch(t1) is not None
    assert ml._GENERATED_TOKEN_RE.fullmatch(t2) is not None
    assert t1 < t2

    # 3. Symlink or regular file planted at .<name>.locktmp raises NotADirectoryError & fails closed.
    victim = tmp_path / "victim_dir"
    victim.mkdir()
    sentinel = victim / "precious.txt"
    sentinel.write_text("keep", encoding="utf-8")
    locktmp.symlink_to(victim, target_is_directory=True)
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(lock_path, timeout=0.5)
    assert ml._scan_reclaim_guards(lock_path, trust_dead=True, instance_id=None)[0] is True
    assert locktmp.is_symlink()
    assert sentinel.read_text(encoding="utf-8") == "keep"

    # Also test release_mkdir_lock refusing a planted symlink at .<name>.locktmp.
    _write_owner_record(lock_path, _dead_owner_record(ml._new_lock_token(), lock_name="ephem.lock"))
    with pytest.raises(NotADirectoryError):
        _operator_release(lock_path)
    assert locktmp.is_symlink()
    assert sentinel.read_text(encoding="utf-8") == "keep"
    locktmp.unlink()
    assert _operator_release(lock_path) is True

    # Regular file at .<name>.locktmp also raises NotADirectoryError.
    locktmp.write_text("not a dir", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        acquire_mkdir_lock(lock_path, timeout=0.5)
    assert locktmp.read_text(encoding="utf-8") == "not a dir"
    locktmp.unlink()


def test_locktmp_concurrent_rmdir_race_live_stress_and_fault_injection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live 2-thread poll_interval=0.0 stress (APFS EINVAL / Windows DELETE_PENDING) + injected EINVAL/ESTALE retries."""
    # 1. Zero-mock live 2-thread contention hammer (500 cycles per thread = 1,000 total).
    lock_path = tmp_path / "stress.lock"
    iterations = 500
    errors: list[BaseException] = []
    completed = [0, 0]
    err_guard = threading.Lock()

    def worker(idx: int) -> None:
        try:
            for _ in range(iterations):
                with mkdir_lock(lock_path, timeout=15.0, poll_interval=0.0):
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

    # 2a. Deterministic real-rmdir race right after _ensure_locktmp_dir during acquire & release.
    hammer_lock = tmp_path / "hammer.lock"
    real_ensure = ml._ensure_locktmp_dir
    rmdir_injected = [0]

    def rmdir_after_ensure(lp: Path) -> Path:
        lt = real_ensure(lp)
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

    # 2b. Concurrent background _try_remove_empty_locktmp thread during repeated acquire + release.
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
            lease = acquire_mkdir_lock(hammer_lock, timeout=5.0, poll_interval=0.0)
            assert lease.release() is True
    finally:
        stop_hammer.set()
        th.join(timeout=5.0)
    assert not th.is_alive()
    assert not hammer_errors
    assert list(tmp_path.iterdir()) == []

    # 3. Deterministic fault injection for EINVAL (macOS APFS) and ESTALE (NFS) across
    #    _prepare_stage_dir, _publish_reclaim_guard, and _probe_fs_now.
    fault_lock = tmp_path / "fault.lock"
    fault_locktmp = _locktmp(fault_lock)
    real_mkdir = os.mkdir
    real_open = os.open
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
        stage_dir, _st = ml._prepare_stage_dir(fault_lock, ml._new_lock_token(), instance_id=None)
        monkeypatch.setattr("os.mkdir", real_mkdir)
        assert mkdir_hits[0] == 2
        assert (stage_dir / LOCK_INFO_FILE_NAME).is_file()
        ml._remove_flat_dir(stage_dir)
        ml._try_remove_empty_locktmp(fault_lock)

        open_hits = [0]

        def flaky_guard_open(
            path: os.PathLike[str] | str,
            flags: int,
            mode: int = 0o777,
            *,
            dir_fd: int | None = None,
            _err_no: int = err_no,
            _hits: list[int] = open_hits,
        ) -> int:
            p = Path(path)
            if p.parent == fault_locktmp and p.name.startswith("clean-") and _hits[0] < 2:
                _hits[0] += 1
                raise OSError(_err_no, f"simulated concurrent rmdir on guard ({_err_no})")
            return real_open(path, flags, mode, dir_fd=dir_fd)

        monkeypatch.setattr("os.open", flaky_guard_open)
        guard_p = ml._publish_reclaim_guard(
            fault_lock, ml._new_lock_token(), raise_on_error=True, instance_id=None
        )
        monkeypatch.setattr("os.open", real_open)
        assert open_hits[0] == 2
        assert guard_p is not None and guard_p.is_file()
        ml._unlink_reclaim_guard(guard_p)
        ml._try_remove_empty_locktmp(fault_lock)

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

    def fail_recovery_inspect(path: Path, *, raise_on_error: bool = False) -> _LockInspection:
        nonlocal inspect_failed_once
        if path == lock_path and dropped_once and not inspect_failed_once:
            inspect_failed_once = True
            assert raise_on_error is True, (
                "lost-reply recovery must inspect with raise_on_error=True"
            )
            raise OSError(
                inspect_errno, "simulated transient inspect failure after lost rename reply"
            )
        return real_inspect(path, raise_on_error=raise_on_error)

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


def test_owner_lock_name_matches_rejects_path_separators_and_symlink_aliases(
    tmp_path: Path,
) -> None:
    """_owner_lock_name_matches rejects path traversal, separators, and symlinked locktmp aliases."""
    lock_path = tmp_path / "real.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()

    assert ml._owner_lock_name_matches(lock_path, locktmp, "real.lock") is True
    for bad_name in ("", ".", "..", "../real.lock", "sub/real.lock", "a\\b", 123, None):
        if bad_name == "a\\b" and os.sep != "\\" and os.altsep != "\\":
            continue
        assert ml._owner_lock_name_matches(lock_path, locktmp, bad_name) is False

    # Planted symlink .alias.locktmp -> .real.lock.locktmp MUST NOT be treated as matching lock_name.
    sym_alias = tmp_path / ".alias.lock.locktmp"
    sym_alias.symlink_to(locktmp, target_is_directory=True)
    assert ml._owner_lock_name_matches(lock_path, locktmp, "alias.lock") is False
    sym_alias.unlink()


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
    """EIO/ESTALE on lock_info.json open/read during lost-rename recovery reconciles orphan lock."""
    # Part 1 (POSIX dir_fd path): inject EIO/ESTALE directly at os.open("lock_info.json", dir_fd=...) or os.read().
    if ml._PINNED_DIR_HANDLES:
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
            if (
                dropped_once
                and not fault_injected
                and dir_fd is not None
                and path == LOCK_INFO_FILE_NAME
            ):
                if fault_point == "open":
                    fault_injected = True
                    raise OSError(fault_errno, f"simulated {fault_errno} on lock_info open")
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
                raise OSError(fault_errno, f"simulated {fault_errno} on lock_info read")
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
                if (
                    ctrl_dropped
                    and not ctrl_injected
                    and dir_fd is not None
                    and path == LOCK_INFO_FILE_NAME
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
            rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
            assert rec["token"] == other.token
        finally:
            assert other.release() is True

    # Part 2 (Windows fallback path, exercised on all platforms): inject EIO/ESTALE on Path.open / fh.read.
    win_lock = tmp_path / "g1_win.lock"
    real_rename = os.rename
    real_path_open: Callable[..., Any] = Path.open
    win_dropped = False
    win_injected = False

    @final
    class _FailingReader:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def __enter__(self) -> _FailingReader:
            return self

        def __exit__(self, *args: object) -> None:
            self._inner.close()

        def read(self, _n: int = -1) -> bytes:
            nonlocal win_injected
            win_injected = True
            raise OSError(fault_errno, f"simulated {fault_errno} on fallback read")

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
            raise FileNotFoundError("simulated lost rename reply (fallback)")

    def win_hook_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        nonlocal win_injected
        if win_dropped and not win_injected and self == win_lock / LOCK_INFO_FILE_NAME:
            if fault_point == "open":
                win_injected = True
                raise OSError(fault_errno, f"simulated {fault_errno} on fallback open")
            return _FailingReader(real_path_open(self, *args, **kwargs))
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(ml, "_PINNED_DIR_HANDLES", False)
    monkeypatch.setattr("os.rename", win_drop_reply)
    monkeypatch.setattr(Path, "open", win_hook_open)
    with pytest.raises(OSError) as win_exc:
        acquire_mkdir_lock(win_lock, timeout=timeout)
    monkeypatch.setattr(Path, "open", real_path_open)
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
    """Mkmkdir_locking() propagates release OSError on normal exit, preserves body exceptions."""
    lock_path = tmp_path / "g2.lock"
    locktmp = _locktmp(lock_path)
    real_open = os.open

    # 1. Normal exit + single-shot ENOSPC on guard creation -> OSError propagates (no silent stranded lock).
    enospc_once = [False]

    def fail_guard_enospc(
        path: os.PathLike[str] | str,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        p = Path(path)
        if p.parent == locktmp and p.name.startswith("clean-") and not enospc_once[0]:
            enospc_once[0] = True
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr("os.open", fail_guard_enospc)
    with pytest.raises(OSError) as normal_exc, mkdir_lock(lock_path, timeout=0.5):
        assert lock_path.is_dir()
    monkeypatch.setattr("os.open", real_open)

    assert normal_exc.value.errno == errno.ENOSPC
    assert enospc_once[0] is True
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
        # 2b. A non-empty one outlasts the retry, so PermissionError propagates.
        pinned = ro_locktmp / "pinned"
        real_retry_s = ml._WIN_RETRY_S
        monkeypatch.setattr(ml, "_WIN_RETRY_S", 0.05)
        try:
            with pytest.raises(PermissionError), mkdir_lock(ro_lock, timeout=0.5):
                ro_locktmp.mkdir(exist_ok=True)
                pinned.write_text("pinned", encoding="utf-8")
                ro_locktmp.chmod(0o555)
            assert ro_lock.is_dir()
        finally:
            monkeypatch.setattr(ml, "_WIN_RETRY_S", real_retry_s)
            if ro_locktmp.exists():
                ro_locktmp.chmod(0o755)
                pinned.unlink(missing_ok=True)
            assert _operator_release(ro_lock) is True
        assert not ro_lock.exists()

    # 3. Body raises RuntimeError("boom") + guard creation fails with ENOSPC -> body exception preserved & warning logged.
    enospc_once[0] = False
    monkeypatch.setattr("os.open", fail_guard_enospc)
    with (
        caplog.at_level(logging.WARNING, logger="strif.mkdir_locking"),
        pytest.raises(RuntimeError, match="boom"),
        mkdir_lock(lock_path, timeout=0.5),
    ):
        raise RuntimeError("boom")
    monkeypatch.setattr("os.open", real_open)

    assert enospc_once[0] is True
    assert any(
        "Failed to release directory lock" in rec.getMessage()
        and str(lock_path) in rec.getMessage()
        for rec in caplog.records
    )
    assert lock_path.is_dir()
    assert _operator_release(lock_path) is True
    assert not lock_path.exists()

    # 4. Split acquire_mkdir_lock() / lock.release() allows exact-owner retry after transient release OSError.
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    enospc_once[0] = False
    monkeypatch.setattr("os.open", fail_guard_enospc)
    with pytest.raises(OSError) as split_exc:
        lease.release()
    monkeypatch.setattr("os.open", real_open)
    assert split_exc.value.errno == errno.ENOSPC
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
def test_huge_digit_format_version_fails_closed_in_lock_info_and_guard(
    tmp_path: Path, huge_format: str
) -> None:
    """5000-digit format components stay on fail-closed paths and never raise ValueError."""
    assert ml._parse_format_version(huge_format) is None

    # 1. Huge format string in lock_info.json -> kind="unexpected" and LockTimeoutError (no ValueError).
    lock_a = tmp_path / "huge_info.lock"
    _write_owner_record(
        lock_a,
        {
            "format": huge_format,
            "lock_name": "huge_info.lock",
            "token": ml._new_lock_token(),
            "owner": _dead_owner_identity(),
        },
    )
    insp = ml._inspect_lock_path(lock_a)
    assert insp.kind == "unexpected"
    assert len(insp.detail) < 200
    with pytest.raises(LockTimeoutError, match="unsupported lock format"):
        acquire_mkdir_lock(lock_a, timeout=0.0, reclaim_dead=True)
    assert (lock_a / LOCK_INFO_FILE_NAME).is_file()

    # 2. Huge format string in guard-* -> fail-closed block_all, preserves body RuntimeError, and next acquire works.
    lock_b = tmp_path / "huge_guard.lock"
    locktmp_b = _locktmp(lock_b)
    locktmp_b.mkdir()
    bad_guard = locktmp_b / f"guard-{ml._new_lock_token()}"
    bad_guard.write_text(
        json.dumps(
            _dead_guard_record(
                ml._new_lock_token(),
                lock_name="huge_guard.lock",
                format_version=huge_format,
            )
        ),
        encoding="utf-8",
    )
    assert ml._scan_reclaim_guards(lock_b, trust_dead=True, instance_id=None) == (True, set())
    assert bad_guard.is_file()

    with (
        pytest.raises(RuntimeError, match="body boom"),
        mkdir_lock(lock_b, timeout=0.5),
    ):
        raise RuntimeError("body boom")

    # Subsequent acquire/release succeeds cleanly while preserving the unrecognized guard intact.
    next_lease = acquire_mkdir_lock(lock_b, timeout=0.5)
    assert next_lease.release() is True
    assert bad_guard.is_file()


def test_malformed_guard_nul_and_unrepresentable_lock_name_preserved_without_crash(
    tmp_path: Path,
) -> None:
    """Embedded NUL and unrepresentable guard lock_names fail closed without ValueError."""
    lock_path = tmp_path / "g4.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()

    nul_name = "bad\x00name"
    surrogate_name = "bad\ud800name"
    assert ml._owner_lock_name_matches(lock_path, locktmp, nul_name) is False
    assert ml._owner_lock_name_matches(lock_path, locktmp, surrogate_name) is False

    nul_guard = locktmp / f"guard-{ml._new_lock_token()}"
    nul_guard.write_text(
        json.dumps(_dead_guard_record(ml._new_lock_token(), lock_name=nul_name)),
        encoding="utf-8",
    )
    surrogate_guard = locktmp / f"guard-{ml._new_lock_token()}"
    surrogate_guard.write_text(
        json.dumps(_dead_guard_record(ml._new_lock_token(), lock_name=surrogate_name)),
        encoding="utf-8",
    )

    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:
        assert lock_path.is_dir()
        assert nul_guard.is_file()
        assert surrogate_guard.is_file()
    finally:
        assert lease.release() is True

    assert nul_guard.is_file()
    assert surrogate_guard.is_file()


def test_nested_owner_schema_structure_and_malformed_owner_fail_closed(tmp_path: Path) -> None:
    """Spec v1.0 schema: lock_info.json and guard-* share nested owner object; flat/malformed records fail closed."""
    lock_path = tmp_path / "schema.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=0.5)
    try:
        info = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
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
            "instance_id",
            "create_time",
            "start_ticks",
        }
        assert owner["pid"] == os.getpid()
        assert owner["host"] == platform.node()

        assert lease.token is not None
        guard_path = ml._publish_reclaim_guard(
            lock_path, lease.token, raise_on_error=True, instance_id=None
        )
        assert guard_path is not None
        try:
            guard = json.loads(guard_path.read_text(encoding="utf-8"))
            assert set(guard.keys()) == {"format", "kind", "lock_name", "target_token", "owner"}
            assert guard["format"] == LOCK_FORMAT_VERSION
            assert guard["kind"] == "reclaim_guard"
            assert guard["lock_name"] == "schema.lock"
            assert guard["target_token"] == lease.token
            guard_owner_raw: object = guard["owner"]
            assert isinstance(guard_owner_raw, dict)
            guard_owner = cast("dict[str, object]", guard_owner_raw)
            assert set(guard_owner.keys()) == owner_keys
        finally:
            ml._unlink_reclaim_guard(guard_path)
    finally:
        assert lease.release() is True

    # Flat old-style records and invalid owner sub-objects fail closed everywhere.
    bad_records: list[dict[str, object]] = [
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "bad.lock",
            "token": ml._new_lock_token(),
            "pid": 2147483647,
            "host": platform.node(),
        },
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "bad.lock",
            "token": ml._new_lock_token(),
            "owner": "not-a-dict",
        },
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "bad.lock",
            "token": ml._new_lock_token(),
            "owner": {"pid": True, "host": platform.node()},
        },
        {
            "format": LOCK_FORMAT_VERSION,
            "lock_name": "bad.lock",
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
        bad_locktmp.mkdir()
        bad_guard = bad_locktmp / f"guard-{ml._new_lock_token()}"
        guard_payload = dict(payload, kind="reclaim_guard", target_token=ml._new_lock_token())
        bad_guard.write_text(json.dumps(guard_payload), encoding="utf-8")
        assert ml._scan_reclaim_guards(bad_lock, trust_dead=True, instance_id=None) == (True, set())
        assert bad_guard.is_file()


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
    "import faulthandler, os, sys, threading, time\n"
    "from pathlib import Path\n"
    "import strif.mkdir_locking as ml\n"
    "lock = Path(sys.argv[1])\n"
    "in_release, resume = threading.Event(), threading.Event()\n"
    "real_touch = ml._touch_dir_nofollow\n"
    "def slow_touch(path):\n"
    "    if threading.current_thread().name == 'releaser' and Path(path).name.startswith('stale-'):\n"
    "        in_release.set()\n"
    "        resume.wait(30)\n"
    "    return real_touch(path)\n"
    "ml._touch_dir_nofollow = slow_touch\n"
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
        foreign = MkdirLock(lease.lock_path, lease.token, lease.dev, lease.ino, pid=lease.pid + 1)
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
    rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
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
    """If `.<name>.locktmp/` vanishes under a release, the release raises and the lock stays held."""
    lock_path = tmp_path / "vanish.lock"
    lease = acquire_mkdir_lock(lock_path)
    real_rename = os.rename
    removed: list[bool] = []

    def remove_admin_dir_first(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if not removed and Path(src) == lock_path and Path(dst).name.startswith("stale-"):
            removed.append(True)
            for entry in _locktmp(lock_path).iterdir():
                entry.unlink()
            _locktmp(lock_path).rmdir()
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", remove_admin_dir_first)
    with pytest.raises(OSError, match="vanished during release"):
        lease.release()
    monkeypatch.setattr("os.rename", real_rename)
    assert removed == [True]
    rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
    assert rec["token"] == lease.token
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


#
# ---- Strict record validation ----


def _own_identity() -> dict[str, object]:
    return ml._build_owner_identity(instance_id=None)


def test_malformed_or_impossible_start_time_never_evicts_live_owner(tmp_path: Path) -> None:
    """Only a recorded start strictly before the live process's start proves PID reuse."""
    own = _own_identity()
    actual_ct = own["create_time"]
    actual_ticks = own["start_ticks"]
    if not isinstance(actual_ct, float):
        pytest.skip("process creation time is unavailable on this platform")

    def live_record(**owner_overrides: object) -> dict[str, object]:
        return _dead_owner_record(owner_overrides={**own, **owner_overrides})

    # Malformed values are outside the schema: the record is unexpected and never reclaimed.
    for bad_ct in ("0", -5.0, 0, float("nan"), True):
        lock_path = tmp_path / "malformed.lock"
        payload = live_record(create_time=bad_ct, start_ticks=None)
        _write_owner_record(lock_path, payload)
        raw = (lock_path / LOCK_INFO_FILE_NAME).read_bytes()
        assert ml._inspect_lock_path(lock_path).kind == "unexpected"
        with pytest.raises(LockTimeoutError, match="invalid owner"):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert (lock_path / LOCK_INFO_FILE_NAME).read_bytes() == raw
        (lock_path / LOCK_INFO_FILE_NAME).unlink()
        lock_path.rmdir()

    # A start after the live process's start is impossible: unknown, never proof of reuse.
    lock_path = tmp_path / "impossible.lock"
    _write_owner_record(lock_path, live_record(create_time=actual_ct + 1000.0, start_ticks=None))
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lock_path.is_dir()
    assert _operator_release(lock_path) is True
    if isinstance(actual_ticks, int):
        _write_owner_record(lock_path, live_record(start_ticks=actual_ticks + 1000))
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.0)
        assert _operator_release(lock_path) is True

    # Control: a valid earlier start on the same live PID is a recycled PID and is reclaimed.
    recycled = live_record(create_time=actual_ct - 30.0, start_ticks=None)
    if isinstance(actual_ticks, int) and actual_ticks > 0:
        recycled = live_record(create_time=actual_ct - 30.0, start_ticks=actual_ticks - 1)
    _write_owner_record(lock_path, recycled)
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True


@pytest.mark.parametrize(
    "lock_name",
    [None, "", "a\x00b.lock", "a/b.lock", "a\\b.lock", ".", "..", ".x.lock.locktmp", "tab\t.lock"],
)
def test_live_record_with_invalid_lock_name_is_never_reclaimed(
    tmp_path: Path, lock_name: str | None
) -> None:
    """A dead owner's record with a missing or unsafe `lock_name` stays intact at `lock_path`."""
    lock_path = tmp_path / "named.lock"
    payload = _dead_owner_record()
    if lock_name is None:
        del payload["lock_name"]
    else:
        payload["lock_name"] = lock_name
    _write_owner_record(lock_path, payload)
    raw = (lock_path / LOCK_INFO_FILE_NAME).read_bytes()
    assert ml._inspect_lock_path(lock_path).kind == "unexpected"
    with pytest.raises(LockTimeoutError, match="invalid lock_name"):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert (lock_path / LOCK_INFO_FILE_NAME).read_bytes() == raw
    assert not _locktmp(lock_path).exists()


def test_non_generated_token_is_unexpected_and_never_leaves_an_unprunable_tombstone(
    tmp_path: Path,
) -> None:
    """The generated token grammar is normative for readers, so no tombstone can escape pruning."""
    lock_path = tmp_path / "grammar.lock"
    _write_owner_record(lock_path, _dead_owner_record("abc_DEF-123"))
    with pytest.raises(LockTimeoutError, match="invalid token"):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lock_path.is_dir()
    assert not _locktmp(lock_path).exists()


def test_timeout_message_neutralizes_hostile_owner_host(tmp_path: Path) -> None:
    """Control characters, lone surrogates, or a huge host never reach the timeout message."""
    for host in ("db01\n\x1b[2J\x1b[H", "h\ud800", "x" * 60_000, "\u202eevil"):
        lock_path = tmp_path / "host.lock"
        _write_owner_record(lock_path, _dead_owner_record(owner_overrides={"host": host}))
        with pytest.raises(LockTimeoutError) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        msg = str(exc_info.value)
        msg.encode("utf-8")
        assert msg.isprintable()
        assert len(msg) < 1_000
        assert exc_info.value.holder_token is None
        (lock_path / LOCK_INFO_FILE_NAME).unlink()
        lock_path.rmdir()
    # A valid host name of the maximum length is shown whole, so operators can find it.
    long_host = "h" * 200 + ".example.internal"
    lock_path = tmp_path / "long_host.lock"
    _write_owner_record(lock_path, _dead_owner_record(owner_overrides={"host": long_host}))
    with pytest.raises(LockTimeoutError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0, reclaim_dead=False)
    assert f"host={long_host!r}" in str(exc_info.value)
    assert _operator_release(lock_path) is True
    for fmt in ("mkdir_lock/v1.0\n\x1b[2J", "x\ud800" * 100, "\u202e" + "y" * 10_000):
        lock_path = tmp_path / "format.lock"
        payload = _dead_owner_record()
        payload["format"] = fmt
        _write_owner_record(lock_path, payload)
        with pytest.raises(LockTimeoutError, match="unsupported lock format") as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.0)
        msg = str(exc_info.value)
        msg.encode("utf-8")
        assert msg.isprintable() and len(msg) < 1_000
        (lock_path / LOCK_INFO_FILE_NAME).unlink()
        lock_path.rmdir()


def test_reserved_and_unsafe_lock_names_are_rejected_at_acquisition(tmp_path: Path) -> None:
    """A lock may not be named like an admin directory, and every writable name is readable."""
    # On a case-insensitive volume `.x.LOCKTMP` is lock `x`'s `.x.locktmp/`, so the
    # reserved suffix is matched in any letter case.
    names = [
        ".a.lock.locktmp",
        ".locktmp",
        ".x.LOCKTMP",
        ".a.lock.LockTmp",
        ".x.loc\u212atmp",
        "tab\t.lock",
        "bad\udcff.lock",
        "x" * 256,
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
    # Ordinary dotted names remain valid.
    with mkdir_lock(tmp_path / ".hidden.lock"):
        pass
    assert list(tmp_path.iterdir()) == []


def test_aged_invalid_guard_does_not_wedge_tombstone_pruning(tmp_path: Path) -> None:
    """One junk `guard-*` file delays tombstone cleanup by at most the retention period."""
    lock_path = tmp_path / "junk.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    junk = locktmp / f"guard-{ml._new_lock_token()}"
    junk.write_bytes(b"not a guard record")

    for _ in range(5):
        with mkdir_lock(lock_path):
            pass
    # While the junk guard is fresh, it fails closed: every release keeps its tombstone.
    assert len(list(locktmp.glob("stale-*"))) == 5

    aged = time.time() - ml._QUARANTINE_RETENTION_S - 60.0
    for entry in locktmp.iterdir():
        os.utime(entry, (aged, aged))
    for _ in range(3):
        with mkdir_lock(lock_path, timeout=0.0):
            pass
    # Expired tombstones are pruned and new releases clean up immediately; the non-empty
    # junk file itself is never deleted (only its owner or an operator may remove it).
    assert list(locktmp.glob("stale-*")) == []
    assert sorted(p.name for p in locktmp.iterdir()) == [junk.name]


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
        if (
            armed[0]
            and dir_fd is not None
            and path == LOCK_INFO_FILE_NAME
            and record_fault != "none"
            and (record_fault == "enoent_always" or not faults_fired)
        ):
            faults_fired.append(record_fault)
            code = {"eio_once": errno.EIO, "estale_once": errno.ESTALE}.get(
                record_fault, errno.ENOENT
            )
            raise OSError(code, os.strerror(code), path)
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
        rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
        assert rec["token"] == lease.token
        assert lease.ino == os.lstat(lock_path).st_ino
        assert lease.release() is True
    elif outcome == "timeout":
        assert isinstance(raised, LockTimeoutError) and holder is not None
        assert raised.holder_token == holder.token
        assert holder.release() is True
    else:
        assert lease is None and type(raised).__name__ == outcome, repr(raised)
        if state == "ours":
            rec = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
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
    _write_owner_record(lock_path, _dead_owner_record(_tok("foreign-proc")))
    monkeypatch.setattr(ml, "_procfs_is_own_pidns", lambda: False)
    assert ml._local_pidns() is None
    assert ml._platform_pid_info(os.getpid()) is None
    owner = ml._build_owner_identity(instance_id=None)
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
        "real_publish = ml._publish_reclaim_guard\n"
        "fired = []\n"
        "def publish(*args, **kwargs):\n"
        "    if not fired:\n"
        "        fired.append(True)\n"
        "        os.kill(os.getpid(), signal.SIGUSR1)\n"
        "    return real_publish(*args, **kwargs)\n"
        "ml._publish_reclaim_guard = publish\n"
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
        if p.name == LOCK_INFO_FILE_NAME and p.parent.name.startswith("stage-") and not pruned:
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
    fails the acquisition with its own error, whatever its class. On Windows CPython builds
    `FileNotFoundError` or `FileExistsError` from some Win32 codes (53, 67, 183), which must
    not read as a vanished stage and restage until the deadline.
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
        if Path(path).name == LOCK_INFO_FILE_NAME and flags & os.O_CREAT:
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
        acquire_mkdir_lock(lock_path, timeout=5.0, poll_interval=0.01)
    elapsed = time.monotonic() - start
    monkeypatch.undo()
    assert attempts == [failing_step]
    assert elapsed < 2.5
    assert list(tmp_path.iterdir()) == []


def test_zero_length_crash_leftovers_are_pruned_after_retention(tmp_path: Path) -> None:
    """
    Zero-length `clean-<id>` and `guard-<id>` files, and stage, clean, and tombstone dirs
    holding an empty record (writer crashes, or data lost in an unclean shutdown), are
    pruned once aged.
    """
    lock_path = tmp_path / "crash.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    clean_file = locktmp / f"clean-{ml._new_lock_token()}"
    clean_file.write_bytes(b"")
    stage_dir = locktmp / f"stage-{ml._new_lock_token()}"
    stage_dir.mkdir()
    (stage_dir / LOCK_INFO_FILE_NAME).write_bytes(b"")
    clean_dir = locktmp / f"clean-{ml._new_lock_token()}"
    clean_dir.mkdir()
    (clean_dir / LOCK_INFO_FILE_NAME).write_bytes(b"")
    empty_guard = locktmp / f"guard-{ml._new_lock_token()}"
    empty_guard.write_bytes(b"")
    stale_dir = locktmp / f"stale-{ml._new_lock_token()}"
    stale_dir.mkdir()
    (stale_dir / LOCK_INFO_FILE_NAME).write_bytes(b"")
    junk_clean = locktmp / f"clean-{ml._new_lock_token()}"
    junk_clean.write_bytes(b"not a guard record")
    everything = sorted(p.name for p in locktmp.iterdir())

    # Fresh leftovers stay: their writers may still be between create and write.
    assert ml._prune_expired_sidecars(lock_path, 60.0, trust_dead=True, instance_id=None) is False
    assert sorted(p.name for p in locktmp.iterdir()) == everything

    old = time.time() - 10_000
    for entry in (
        clean_file,
        stage_dir / LOCK_INFO_FILE_NAME,
        clean_dir / LOCK_INFO_FILE_NAME,
        stale_dir / LOCK_INFO_FILE_NAME,
        empty_guard,
        junk_clean,
        stage_dir,
        clean_dir,
        stale_dir,
    ):
        os.utime(entry, (old, old))
    assert ml._prune_expired_sidecars(lock_path, 60.0, trust_dead=True, instance_id=None) is True
    # A non-empty unrecognised record stays.
    assert sorted(p.name for p in locktmp.iterdir()) == [junk_clean.name]


def test_release_whose_rename_reply_is_lost_reports_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A release rename that committed but reported ENOENT still releases cleanly."""
    lock_path = tmp_path / "lost_reply.lock"
    real_rename = os.rename
    lost: list[str] = []

    def lost_reply_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        real_rename(src, dst, *args, **kwargs)
        if Path(src) == lock_path and Path(dst).name.startswith("stale-") and not lost:
            lost.append(Path(dst).name)
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(src))

    with mkdir_lock(lock_path) as lease:
        monkeypatch.setattr("os.rename", lost_reply_rename)
    assert lost == [f"stale-{lease.token}"]
    assert list(tmp_path.iterdir()) == []

    lost.clear()
    lease = acquire_mkdir_lock(lock_path)
    assert lease.release() is True
    assert lost == [f"stale-{lease.token}"]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("node", ["bell\x07host", "bidi\u202eoverride", "h" * 256])
def test_unusual_node_name_is_recorded_as_unknown_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, node: str
) -> None:
    """A node name the reader would reject is recorded as `""`, so the lock still works."""
    monkeypatch.setattr(platform, "node", lambda: node)
    lock_path = tmp_path / "node.lock"
    lease = acquire_mkdir_lock(lock_path, timeout=1.0)
    info = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
    assert info["owner"]["host"] == ""
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


def test_every_record_the_writer_produces_passes_its_reader(tmp_path: Path) -> None:
    """Owner, lock record, and guard record written here are accepted by the strict readers."""
    owner = ml._build_owner_identity(instance_id=None)
    assert ml._validate_owner(owner) is not None
    lock_path = tmp_path / "roundtrip.lock"
    lease = acquire_mkdir_lock(lock_path)
    assert ml._parse_lock_info((lock_path / LOCK_INFO_FILE_NAME).read_bytes()) is not None
    guard_path = ml._publish_reclaim_guard(
        lock_path, lease.token, raise_on_error=True, instance_id=None
    )
    try:
        status, guard = ml._read_reclaim_guard_file(guard_path)
        assert status == "ok" and guard is not None
    finally:
        ml._unlink_reclaim_guard(guard_path)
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
    """EACCES, EPERM, and EBUSY from the release rename or guard publication are retried."""
    lock_path = tmp_path / "transient.lock"
    real_rename = os.rename
    real_open = os.open
    rename_failures = 0
    open_failures = 0

    def flaky_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal rename_failures
        if Path(src) == lock_path and Path(dst).name.startswith("stale-") and rename_failures < 3:
            rename_failures += 1
            raise OSError(err, os.strerror(err), str(src))
        real_rename(src, dst, *args, **kwargs)

    def flaky_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        nonlocal open_failures
        p = Path(path)
        if p.parent == _locktmp(lock_path) and p.name.startswith("clean-") and open_failures < 2:
            open_failures += 1
            raise OSError(err, os.strerror(err), str(path))
        return real_open(path, flags, mode, dir_fd=dir_fd)

    lease = acquire_mkdir_lock(lock_path)
    monkeypatch.setattr("os.rename", flaky_rename)
    monkeypatch.setattr("os.open", flaky_open)
    assert lease.release() is True
    monkeypatch.undo()
    assert (rename_failures, open_failures) == (3, 2)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission semantics")
def test_persistent_release_denial_raises_after_bounded_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A denial that outlasts the retry window raises with the hint; the lock stays held."""
    lock_path = tmp_path / "denied.lock"
    real_rename = os.rename

    def deny_release(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        if Path(src) == lock_path and Path(dst).name.startswith("stale-"):
            raise PermissionError(errno.EACCES, "Permission denied", str(src))
        real_rename(src, dst, *args, **kwargs)

    lease = acquire_mkdir_lock(lock_path)
    monkeypatch.setattr(ml, "_WIN_RETRY_S", 0.05)
    monkeypatch.setattr("os.rename", deny_release)
    with pytest.raises(PermissionError, match="same user"):
        lease.release()
    monkeypatch.undo()
    assert (lock_path / LOCK_INFO_FILE_NAME).is_file()
    assert not _locktmp(lock_path).exists()
    assert lease.release() is True
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission semantics")
def test_quarantine_denial_names_cross_user_only_for_another_users_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A denied quarantine of this user's dead lock is transient; of another user's, it is not."""
    lock_path = tmp_path / "quarantine_denied.lock"
    _write_owner_record(lock_path, _dead_owner_record(_tok("q-denied")))
    insp = ml._inspect_lock_path(lock_path)
    real_rename = os.rename
    denials = 0

    def deny_quarantine(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        nonlocal denials
        if Path(src) == lock_path and Path(dst).name.startswith("stale-"):
            denials += 1
            raise PermissionError(errno.EACCES, "Permission denied", str(src))
        real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr("os.rename", deny_quarantine)
    assert ml._quarantine_dead_lock(lock_path, insp, own_uid=insp.uid, instance_id=None) == "failed"
    assert (
        ml._quarantine_dead_lock(lock_path, insp, own_uid=insp.uid + 1, instance_id=None)
        == "denied"
    )
    with caplog.at_level(logging.WARNING, logger=ml.log.name):
        with pytest.raises(LockTimeoutError):
            acquire_mkdir_lock(lock_path, timeout=0.05, poll_interval=0.01)
    assert denials >= 3
    assert "Cannot reclaim" not in caplog.text
    monkeypatch.undo()
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True
    # The reclaimed generation's tombstone stays for the retention period, by design.
    assert [p.name for p in tmp_path.iterdir()] == [_locktmp(lock_path).name]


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


@pytest.mark.skipif(
    (ml._local_boot_id() or "boot:").startswith("boot:"), reason="needs an exact kernel boot id"
)
def test_owner_from_an_earlier_boot_of_this_host_is_reclaimed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same host and initial PID namespace, another exact boot id: every such owner has exited."""
    lock_path = tmp_path / "reboot.lock"
    if sys.platform.startswith("linux"):
        # The rule holds only in the initial PID namespace; pin it so the test means the same
        # thing when the suite itself runs in a container.
        def initial_pidns(**_kwargs: bool) -> str:
            return ml._INITIAL_PIDNS

        monkeypatch.setattr(ml, "_local_pidns", initial_pidns)
    # A PID that is alive now: the boot rule decides without probing it.
    live_pid_overrides: dict[str, object] = {
        "boot_id": _EARLIER_BOOT_ID,
        "pid": os.getpid(),
        "create_time": None,
        "start_ticks": None,
    }
    _write_owner_record(
        lock_path, _dead_owner_record(_tok("reboot"), owner_overrides=live_pid_overrides)
    )
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True

    # Not provable: another machine id (a second machine with this host name), another
    # PID namespace, or a `boot:<seconds>` fallback on either side.
    for label, overrides in [
        ("reboot-other-machine", {**live_pid_overrides, "machine_id": "f" * 32}),
        ("reboot-other-pidns", {**live_pid_overrides, "pidns": "pid:[9999999999]"}),
        ("reboot-fallback", {**live_pid_overrides, "boot_id": "boot:1"}),
    ]:
        _write_owner_record(lock_path, _dead_owner_record(_tok(label), owner_overrides=overrides))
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
                _tok("reboot-unknown-machine"),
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
            _tok("reboot-generic-host"), owner_overrides={**live_pid_overrides, "host": "localhost"}
        ),
    )
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    assert _operator_release(lock_path) is True
    # The reclaimed generation's tombstone stays for the retention period, by design.
    assert [p.name for p in tmp_path.iterdir()] == [_locktmp(lock_path).name]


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
    owner: dict[str, object] = {
        "pid": 4242,
        "host": "worker-01.example",
        "machine_id": "a" * 32,
        "instance_id": None,
        "boot_id": _EARLIER_BOOT_ID,
        "pidns": recorded_pidns,
        "timens": None,
        "create_time": None,
        "start_ticks": None,
    }
    assert ml._probe_owner_liveness(owner, instance_id=None) is expected


_LINUX_BOOT_ID = "0f1e2d3c-4b5a-4697-8a8b-9c0d1e2f3a4b"
_MACOS_BOOT_ID = _LINUX_BOOT_ID.upper()


@pytest.mark.parametrize(
    ("label", "platform_name", "local_boot_id", "recorded_boot_id", "expected"),
    [
        # Another boot in the kernel's own form proves the owner dead.
        ("linux-other-boot", "linux", _LINUX_BOOT_ID, _EARLIER_BOOT_ID, False),
        (
            "macos-other-boot",
            "darwin",
            _MACOS_BOOT_ID,
            "A1B2C3D4-0000-4000-8000-00000000000F",
            False,
        ),
        # This boot written another way is not an exact boot id: unknown, never dead.
        ("linux-upper-case", "linux", _LINUX_BOOT_ID, _LINUX_BOOT_ID.upper(), None),
        ("linux-no-hyphens", "linux", _LINUX_BOOT_ID, _LINUX_BOOT_ID.replace("-", ""), None),
        ("linux-braces", "linux", _LINUX_BOOT_ID, f"{{{_LINUX_BOOT_ID}}}", None),
        ("linux-other-prefix", "linux", _LINUX_BOOT_ID, "btime:1766150796", None),
        ("linux-boot-fallback", "linux", _LINUX_BOOT_ID, "boot:1766150796", None),
        ("macos-lower-case", "darwin", _MACOS_BOOT_ID, _LINUX_BOOT_ID, None),
        ("macos-no-hyphens", "darwin", _MACOS_BOOT_ID, _MACOS_BOOT_ID.replace("-", ""), None),
        # A reader whose own boot id is not in the canonical form proves nothing either.
        ("linux-reader-upper-case", "linux", _LINUX_BOOT_ID.upper(), _EARLIER_BOOT_ID, None),
        ("macos-reader-lower-case", "darwin", _LINUX_BOOT_ID, _EARLIER_BOOT_ID, None),
    ],
)
def test_earlier_boot_rule_takes_only_canonical_kernel_boot_ids(
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    platform_name: str,
    local_boot_id: str,
    recorded_boot_id: str,
    expected: bool | None,
) -> None:
    """
    Review N1: rule 6.2 takes a boot id as exact only in its platform's canonical form, so
    the same boot written another way (upper case, no hyphens, another prefix) is unknown.
    """
    del label

    def probe_must_not_run(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("a boot mismatch is decided without probing the PID")

    linux = platform_name == "linux"

    def pidns(**_kwargs: bool) -> str | None:
        return ml._INITIAL_PIDNS if linux else None

    monkeypatch.setattr(sys, "platform", platform_name)
    monkeypatch.setattr(platform, "node", lambda: "worker-01.example")
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "a" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: local_boot_id)
    monkeypatch.setattr(ml, "_local_pidns", pidns)
    monkeypatch.setattr(ml, "_probe_local_pid", probe_must_not_run)
    owner: dict[str, object] = {
        "pid": 4242,
        "host": "worker-01.example",
        "machine_id": "a" * 32,
        "instance_id": None,
        "boot_id": recorded_boot_id,
        "pidns": ml._INITIAL_PIDNS if linux else None,
        "timens": None,
        "create_time": None,
        "start_ticks": None,
    }
    assert ml._probe_owner_liveness(owner, instance_id=None) is expected


@pytest.mark.skipif(
    (ml._local_boot_id() or "boot:").startswith("boot:"), reason="needs an exact kernel boot id"
)
def test_this_boot_written_another_way_never_proves_a_live_owner_dead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Review N1, the reviewer's reproduction: this process's own record, with only its
    `boot_id` rewritten, is alive as written and unknown in any other form.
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
    owner = ml._build_owner_identity(instance_id=None)
    assert owner["boot_id"] == current
    assert ml._probe_owner_liveness(owner, instance_id=None) is True
    rewrites = {
        current.swapcase(),
        current.replace("-", ""),
        f"{{{current}}}",
        "btime:1766150796",
    } - {current}
    for rewritten in sorted(rewrites):
        assert (
            ml._probe_owner_liveness({**owner, "boot_id": rewritten}, instance_id=None) is None
        ), rewritten
    # Another boot in the canonical form is still proof that the owner exited.
    other = "00000000-0000-4000-8000-000000000000"
    assert ml._probe_owner_liveness({**owner, "boot_id": other}, instance_id=None) is False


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
    monkeypatch: pytest.MonkeyPatch, host: str, expected: bool
) -> None:
    """
    Review N5: an empty host, and the generic names that unrelated machines share (among
    them `(none)`, the kernel's default node name), never prove an earlier boot.
    """
    monkeypatch.setattr(sys, "platform", "linux")
    assert (
        ml._is_earlier_boot_of_this_machine(
            host, "a" * 32, ml._INITIAL_PIDNS, _EARLIER_BOOT_ID, _LINUX_BOOT_ID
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
        "instance_id": None,
        "boot_id": _EARLIER_BOOT_ID,
        "pidns": ml._INITIAL_PIDNS,
        "timens": None,
        "create_time": None,
        "start_ticks": None,
    }
    assert ml._probe_owner_liveness(owner, instance_id=None) is (False if expected else None)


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
        "instance_id": None,
        "boot_id": _EARLIER_BOOT_ID,
        "pidns": _CONTAINER_PIDNS,
        "timens": "time:[4026531834]",
        "create_time": None,
        "start_ticks": None,
    }
    assert ml._probe_owner_liveness(owner, instance_id=None) is False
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
    "instance_id = None if sys.argv[4] == '-' else sys.argv[4]\n"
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
    "import strif.mkdir_locking as ml\n"
    "from strif import LockTimeoutError, acquire_mkdir_lock\n"
    "try:\n"
    "    acquire_mkdir_lock(lock, timeout=1.0, poll_interval=0.02,\n"
    "                       instance_id=instance_id).release()\n"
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
    "ID_ENV = 'STRIF_LOCK_INSTANCE_ID'\n"
    "def instance_ids(name):\n"
    "    if 'same-id' in name:\n"
    "        return 'pod-0', 'pod-0'\n"
    "    if 'other-id' in name:\n"
    "        return 'pod-0', 'pod-1'\n"
    "    if 'holder-id' in name:\n"
    "        return 'pod-0', '-'\n"
    "    if 'contender-id' in name:\n"
    "        return '-', 'pod-0'\n"
    "    return '-', '-'\n"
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
    "    holder_id, contender_id = instance_ids(name)\n"
    "    env = {k: v for k, v in os.environ.items() if k != ID_ENV}\n"
    "    if holder_id != '-':\n"
    "        env[ID_ENV] = holder_id\n"
    "    holder = subprocess.Popen([sys.executable, '-c', holder_src, str(lock), str(ready),\n"
    "                               str(go)], stdout=subprocess.PIPE, text=True, env=env)\n"
    "    deadline = time.monotonic() + 30.0\n"
    "    while not ready.exists() and holder.poll() is None and time.monotonic() < deadline:\n"
    "        time.sleep(0.01)\n"
    "    token = ready.read_text(encoding='utf-8')\n"
    "    record = json.loads((lock / 'lock_info.json').read_text(encoding='utf-8'))\n"
    "    live = name.startswith('live')\n"
    "    if not live:\n"
    "        holder.kill()\n"
    "        holder.wait()\n"
    "    boot = '11111111-2222-4333-8444-555555555555' if 'reboot' in name else '-'\n"
    "    mid = 'fedcba9876543210fedcba9876543210' if 'other-machine' in name else '-'\n"
    "    # A container restart: the contender runs in a new PID namespace of this boot.\n"
    "    fresh = ['--pid', '--fork', '--mount-proc'] if 'restart' in name else []\n"
    "    c = subprocess.run(['unshare', '--mount', *fresh, sys.executable, '-c',\n"
    "                        contender_src, str(lock), boot, mid, contender_id],\n"
    "                       capture_output=True, text=True, timeout=60.0)\n"
    "    if c.returncode == 77 or c.stderr.startswith('unshare:'):\n"
    "        setup_failed(c.stderr)\n"
    "    entry = {'contender': json.loads(c.stdout) if c.returncode == 0 else c.stderr,\n"
    "             'holder_instance_id': record['owner']['instance_id']}\n"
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
    out = _run_namespace_scenarios(
        tmp_path / "host", fresh_pidns=False, scenarios=["dead-reboot", "live-same-boot"]
    )
    assert out["pidns"] == ml._INITIAL_PIDNS, out
    assert out["dead-reboot"]["contender"]["result"] == "acquired", out
    assert out["dead-reboot"]["operator_release"] is False, out
    assert out["live-same-boot"]["contender"]["result"] == "timeout", out
    assert out["live-same-boot"]["holder"] == "released", out


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux PID namespaces")
def test_instance_id_reclaims_across_a_real_container_restart(tmp_path: Path) -> None:
    """
    Real namespaces for the instance-id rule: the holder runs in one PID namespace (a
    container) with `STRIF_LOCK_INSTANCE_ID` set, dies, and the contender runs in a new
    PID namespace of the same boot (the container restarted) or under another boot id (the
    host rebooted). With equal ids the dead holder is reclaimed; with different or missing
    ids the default rules keep the lock for an operator.
    """
    out = _run_namespace_scenarios(
        tmp_path / "restart",
        fresh_pidns=True,
        scenarios=[
            "dead-restart-same-id",
            "dead-reboot-same-id",
            "dead-restart-other-id",
            "dead-restart-holder-id",
            "dead-restart-contender-id",
            "dead-restart",
            "live-same-id",
        ],
    )
    assert out["pidns"] != ml._INITIAL_PIDNS, out
    restarted = out["dead-restart-same-id"]
    assert restarted["holder_instance_id"] == "pod-0", out
    assert restarted["contender"]["pidns"] != out["pidns"], out
    assert restarted["contender"]["boot_id"] == out["boot_id"], out
    assert restarted["contender"]["result"] == "acquired", out
    assert restarted["operator_release"] is False, out
    rebooted = out["dead-reboot-same-id"]
    assert rebooted["contender"]["pidns"] == out["pidns"], out
    assert rebooted["contender"]["boot_id"] != out["boot_id"], out
    assert rebooted["contender"]["result"] == "acquired", out
    assert rebooted["operator_release"] is False, out
    # Different or missing ids: the default rules, which never cross a container restart.
    for name, holder_id in [
        ("dead-restart-other-id", "pod-0"),
        ("dead-restart-holder-id", "pod-0"),
        ("dead-restart-contender-id", None),
        ("dead-restart", None),
    ]:
        assert out[name]["holder_instance_id"] == holder_id, (name, out)
        assert out[name]["contender"]["pidns"] != out["pidns"], (name, out)
        assert out[name]["contender"]["result"] == "timeout", (name, out)
        assert out[name]["operator_release"] is True, (name, out)
    # In the holder's own boot and PID namespace an equal id still probes the holder.
    assert out["live-same-id"]["contender"]["result"] == "timeout", out
    assert out["live-same-id"]["holder"] == "released", out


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


def _write_guard(locktmp: Path, lock_name: str, target_token: str) -> Path:
    """A schema-valid `guard-<id>` whose owner is a dead local PID."""
    guard = locktmp / f"guard-{ml._new_lock_token()}"
    record = {
        "format": LOCK_FORMAT_VERSION,
        "kind": "reclaim_guard",
        "lock_name": lock_name,
        "target_token": target_token,
        "owner": _dead_owner_identity(),
    }
    guard.write_text(json.dumps(record), encoding="utf-8")
    return guard


def test_reclaim_dead_false_never_acts_on_a_dead_looking_guard(tmp_path: Path) -> None:
    """With `reclaim_dead=False` a guard whose owner looks dead is neither deleted nor ignored."""
    lock_path = tmp_path / "guards.lock"
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    target = _tok("dead-guard-target")
    guard = _write_guard(locktmp, lock_path.name, target)
    tombstone = locktmp / f"stale-{target}"
    _write_owner_record(tombstone, _dead_owner_record(target, lock_name=lock_path.name))
    aged = time.time() - 10_000
    for entry in (tombstone / LOCK_INFO_FILE_NAME, tombstone, guard):
        os.utime(entry, (aged, aged))

    with mkdir_lock(lock_path, timeout=0.0, reclaim_dead=False):
        pass
    assert guard.is_file()
    assert tombstone.is_dir()

    # The default trusts the proof: the dead guard goes, then the aged tombstone it protected.
    with mkdir_lock(lock_path, timeout=0.0):
        pass
    assert list(tmp_path.iterdir()) == []


def test_release_keeps_a_tombstone_that_a_dead_looking_guard_protects(tmp_path: Path) -> None:
    """A release acts on no liveness inference; retention pruning removes the leftovers."""
    lock_path = tmp_path / "keep.lock"
    lease = acquire_mkdir_lock(lock_path)
    locktmp = _locktmp(lock_path)
    locktmp.mkdir()
    guard = _write_guard(locktmp, lock_path.name, lease.token)
    assert lease.release() is True
    tombstone = locktmp / f"stale-{lease.token}"
    assert tombstone.is_dir()
    assert guard.is_file()

    aged = time.time() - 10_000
    for entry in (tombstone / LOCK_INFO_FILE_NAME, tombstone, guard):
        os.utime(entry, (aged, aged))
    with mkdir_lock(lock_path, timeout=0.0):
        pass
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
        "instance_id": None,
        "boot_id": "boot:1000",  # an earlier boot, or the same boot across a clock step
        "pidns": None,
        "timens": None,
        "create_time": 5.0,
        "start_ticks": None,
    }
    assert ml._probe_owner_liveness(owner, instance_id=None) is False
    assert probed == [1234]
    # Another machine with this host name, or an unknown machine id: unknown, no probe.
    assert ml._probe_owner_liveness({**owner, "machine_id": "b" * 32}, instance_id=None) is None
    assert ml._probe_owner_liveness({**owner, "machine_id": None}, instance_id=None) is None
    monkeypatch.setattr(ml, "_local_machine_id", no_machine_id)
    assert ml._probe_owner_liveness({**owner, "machine_id": None}, instance_id=None) is None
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
        _dead_owner_record(_tok("win-other-boot"), owner_overrides={"boot_id": "boot:1"}),
    )
    lease = acquire_mkdir_lock(lock_path, timeout=0.0)
    assert lease.release() is True
    # A live PID with no recorded creation time is never reclaimed.
    _write_owner_record(
        lock_path,
        _dead_owner_record(
            _tok("win-live"),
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
    with mkdir_lock(lock_path):
        text = (lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8")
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
    """The staged record (and, on POSIX, its directory) is flushed before the commit."""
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
    with mkdir_lock(lock_path):
        pass
    expected = (
        ["flush-file", "commit"]
        if sys.platform == "win32"
        else ["flush-file", "flush-dir", "commit"]
    )
    assert events == expected

    # A filesystem without flush support still locks; a failed flush fails the acquire.
    def unsupported_fsync(_fd: int) -> None:
        raise OSError(errno.EINVAL, "fsync not supported")

    def failing_flush(_fd: int) -> None:
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(ml, "_fsync_if_supported", real_flush)
    if sys.platform != "win32":
        monkeypatch.setattr(os, "fsync", unsupported_fsync)
        with mkdir_lock(lock_path):
            pass
    monkeypatch.setattr(ml, "_fsync_if_supported", failing_flush)
    with pytest.raises(OSError) as exc_info:
        acquire_mkdir_lock(lock_path, timeout=0.0)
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
    monkeypatch.setattr(ml, "_release_mkdir_lock", failing_release)
    monkeypatch.setattr(ml, "_RECONCILE_POLL_S", 0.0)
    with (
        caplog.at_level(logging.WARNING, logger="strif.mkdir_locking"),
        pytest.raises(OSError) as exc_info,
    ):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    token = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))["token"]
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
    real_release = ml._release_mkdir_lock

    def counting_release(*args: Any, **kwargs: Any) -> bool:
        calls.append(args)
        return real_release(*args, **kwargs)

    monkeypatch.setattr(ml, "_release_mkdir_lock", counting_release)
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
def test_root_holder_is_never_shut_out_of_a_waiters_locktmp(tmp_path: Path) -> None:
    """Root can write into any `.locktmp/`, so a waiter on root's lock may wait."""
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


def test_operator_release_takes_a_path_a_token_and_an_instance_id() -> None:
    """
    The public release is token-bound, and its `instance_id` only labels its guard; inode
    binding stays inside `MkdirLock.release()`.
    """
    assert list(inspect.signature(release_mkdir_lock).parameters) == [
        "lock_path",
        "token",
        "instance_id",
    ]
    assert not hasattr(strif, "LOCK_QUARANTINE_RETENTION_S")


#
# ---- Instance ids (rule 6 with `owner.instance_id`) ----

_BOOT_NOW = "11111111-2222-4333-8444-555555555555"
_PIDNS_NOW = "pid:[4026532999]"
_TIMENS = "time:[4026531834]"


@pytest.mark.parametrize(
    (
        "label",
        "reader_id",
        "recorded_id",
        "same_machine",
        "recorded",
        "reader",
        "expected",
    ),
    [
        # Equal ids: a run outside the reader's boot or PID namespace is over.
        ("same-run", "web-0", "web-0", False, (_BOOT_NOW, _PIDNS_NOW, _TIMENS), None, "probe"),
        (
            "other-boot",
            "web-0",
            "web-0",
            False,
            (_EARLIER_BOOT_ID, _PIDNS_NOW, _TIMENS),
            None,
            False,
        ),
        ("restart", "web-0", "web-0", False, (_BOOT_NOW, _CONTAINER_PIDNS, _TIMENS), None, False),
        (
            "other-boot-and-pidns",
            "web-0",
            "web-0",
            False,
            (_EARLIER_BOOT_ID, _CONTAINER_PIDNS, _TIMENS),
            None,
            False,
        ),
        (
            "other-timens",
            "web-0",
            "web-0",
            False,
            (_BOOT_NOW, _PIDNS_NOW, "time:[4026532400]"),
            None,
            None,
        ),
        (
            "inexact-recorded-boot",
            "web-0",
            "web-0",
            False,
            (_EARLIER_BOOT_ID.replace("-", ""), _PIDNS_NOW, _TIMENS),
            None,
            None,
        ),
        ("unrecorded-pidns", "web-0", "web-0", False, (_BOOT_NOW, None, _TIMENS), None, None),
        (
            "unrecorded-pidns-other-boot",
            "web-0",
            "web-0",
            False,
            (_EARLIER_BOOT_ID, None, _TIMENS),
            None,
            False,
        ),
        (
            "reader-pidns-unknown",
            "web-0",
            "web-0",
            False,
            (_BOOT_NOW, _PIDNS_NOW, _TIMENS),
            (_BOOT_NOW, None),
            None,
        ),
        (
            "reader-pidns-unknown-other-boot",
            "web-0",
            "web-0",
            False,
            (_EARLIER_BOOT_ID, _PIDNS_NOW, _TIMENS),
            (_BOOT_NOW, None),
            False,
        ),
        (
            "reader-boot-unknown",
            "web-0",
            "web-0",
            False,
            (_BOOT_NOW, _PIDNS_NOW, _TIMENS),
            (None, _PIDNS_NOW),
            None,
        ),
        (
            "reader-boot-unknown-restart",
            "web-0",
            "web-0",
            False,
            (_BOOT_NOW, _CONTAINER_PIDNS, _TIMENS),
            (None, _PIDNS_NOW),
            False,
        ),
        # Different or missing ids: the default rules, which need this host and machine id.
        (
            "other-id-restart",
            "web-0",
            "web-1",
            False,
            (_BOOT_NOW, _CONTAINER_PIDNS, _TIMENS),
            None,
            None,
        ),
        (
            "other-id-other-boot",
            "web-0",
            "web-1",
            False,
            (_EARLIER_BOOT_ID, _PIDNS_NOW, _TIMENS),
            None,
            None,
        ),
        (
            "other-id-same-run",
            "web-0",
            "web-1",
            False,
            (_BOOT_NOW, _PIDNS_NOW, _TIMENS),
            None,
            None,
        ),
        ("unrecorded-id", "web-0", None, False, (_BOOT_NOW, _CONTAINER_PIDNS, _TIMENS), None, None),
        (
            "reader-without-id",
            None,
            "web-0",
            False,
            (_BOOT_NOW, _CONTAINER_PIDNS, _TIMENS),
            None,
            None,
        ),
        ("no-ids", None, None, False, (_EARLIER_BOOT_ID, _CONTAINER_PIDNS, _TIMENS), None, None),
        (
            "other-id-same-machine",
            "web-0",
            "web-1",
            True,
            (_BOOT_NOW, _PIDNS_NOW, _TIMENS),
            None,
            "probe",
        ),
        ("no-ids-same-machine", None, None, True, (_BOOT_NOW, _PIDNS_NOW, _TIMENS), None, "probe"),
    ],
)
def test_instance_id_decision_table(
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    reader_id: str | None,
    recorded_id: str | None,
    same_machine: bool,
    recorded: tuple[str | None, str | None, str | None],
    reader: tuple[str | None, str | None] | None,
    expected: bool | str | None,
) -> None:
    """
    Rule 6 with instance ids on Linux. The record comes from another node (another host
    name and machine id, as for a pod rescheduled elsewhere) unless `same_machine`; the
    reader is a container (a non-initial PID namespace). `"probe"` means the verdict is
    the process probe's (rules 6.3 and 6.4).
    """
    del label
    probed: list[object] = []

    def record_probe(pid: object, **_kwargs: object) -> bool:
        probed.append(pid)
        return False

    reader_boot, reader_pidns = reader if reader is not None else (_BOOT_NOW, _PIDNS_NOW)

    def pidns(**_kwargs: bool) -> str | None:
        return reader_pidns

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "node", lambda: "web-0.node-b.example")
    monkeypatch.setattr(ml, "_local_machine_id", lambda: "b" * 32)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: reader_boot)
    monkeypatch.setattr(ml, "_local_pidns", pidns)
    monkeypatch.setattr(ml, "_local_timens", lambda: _TIMENS)
    monkeypatch.setattr(ml, "_probe_local_pid", record_probe)
    rec_boot, rec_pidns, rec_timens = recorded
    owner: dict[str, object] = {
        "pid": 4242,
        "host": "web-0.node-b.example" if same_machine else "web-0.node-a.example",
        "machine_id": "b" * 32 if same_machine else "a" * 32,
        "boot_id": rec_boot,
        "pidns": rec_pidns,
        "timens": rec_timens,
        "instance_id": recorded_id,
        "create_time": None,
        "start_ticks": None,
    }
    assert ml._validate_owner(owner) is not None
    verdict = ml._probe_owner_liveness(owner, instance_id=reader_id)
    if expected == "probe":
        assert verdict is False
        assert probed == [4242]
    else:
        assert verdict is expected
        assert probed == []


@pytest.mark.parametrize(
    ("label", "platform_name", "same_id", "rec_boot", "rec_machine", "reader_machine", "expected"),
    [
        # macOS: exact boot ids (kern.bootsessionuuid) prove another run; no PID namespaces.
        ("macos-other-boot", "darwin", True, _EARLIER_BOOT_ID.upper(), "a" * 32, "b" * 32, False),
        ("macos-same-boot", "darwin", True, _BOOT_NOW.upper(), "a" * 32, "b" * 32, "probe"),
        ("macos-other-id", "darwin", False, _EARLIER_BOOT_ID.upper(), "a" * 32, "b" * 32, None),
        # A `boot:<seconds>` fallback never proves another run, but scopes the probe.
        ("macos-fallback-close", "darwin", True, "boot:1000003", "a" * 32, "b" * 32, "probe"),
        ("macos-fallback-far", "darwin", True, "boot:5000", "a" * 32, "b" * 32, None),
        # Windows: no exact boot id; the instance id scopes the absolute-time PID probe in
        # place of the machine id.
        ("windows-same-id", "win32", True, "boot:1000", "a" * 32, "b" * 32, "probe"),
        ("windows-same-id-unknown-machine", "win32", True, "boot:1000", None, None, "probe"),
        ("windows-other-id", "win32", False, "boot:1000", "a" * 32, "b" * 32, None),
        ("windows-other-id-same-machine", "win32", False, "boot:1000", "b" * 32, "b" * 32, "probe"),
    ],
)
def test_instance_id_rule_on_macos_and_windows(
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    platform_name: str,
    same_id: bool,
    rec_boot: str,
    rec_machine: str | None,
    reader_machine: str | None,
    expected: bool | str | None,
) -> None:
    """The instance-id rule where there are no PID namespaces, through the one judge."""
    del label
    probed: list[object] = []

    def record_probe(pid: object, **_kwargs: object) -> bool:
        probed.append(pid)
        return False

    def no_pidns(**_kwargs: bool) -> None:
        return None

    reader_boot = _BOOT_NOW.upper() if platform_name == "darwin" else "boot:2000000000"
    if rec_boot.startswith("boot:1000003"):
        reader_boot = "boot:1000000"
    monkeypatch.setattr(sys, "platform", platform_name)
    monkeypatch.setattr(platform, "node", lambda: "web-0.node-b.example")
    monkeypatch.setattr(ml, "_local_machine_id", lambda: reader_machine)
    monkeypatch.setattr(ml, "_local_boot_id", lambda: reader_boot)
    monkeypatch.setattr(ml, "_local_pidns", no_pidns)
    monkeypatch.setattr(ml, "_local_timens", lambda: None)
    monkeypatch.setattr(ml, "_probe_local_pid", record_probe)
    owner: dict[str, object] = {
        "pid": 4242,
        "host": "web-0.node-b.example" if rec_machine == reader_machine else "web-0.node-a.example",
        "machine_id": rec_machine,
        "boot_id": rec_boot,
        "pidns": None,
        "timens": None,
        "instance_id": "web-0",
        "create_time": 5.0,
        "start_ticks": None,
    }
    verdict = ml._probe_owner_liveness(owner, instance_id="web-0" if same_id else "web-1")
    if expected == "probe":
        assert verdict is False
        assert probed == [4242]
    else:
        assert verdict is expected
        assert probed == []


def _recorded_instance_id(lock_path: Path) -> object:
    record = json.loads((lock_path / LOCK_INFO_FILE_NAME).read_text(encoding="utf-8"))
    return record["owner"]["instance_id"]


def test_instance_id_comes_from_the_argument_or_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit `instance_id` wins; `None` reads `STRIF_LOCK_INSTANCE_ID`; empty is none."""
    assert LOCK_INSTANCE_ID_ENV == "STRIF_LOCK_INSTANCE_ID"
    lock_path = tmp_path / "ids.lock"
    recorded: list[object] = []
    real_build = ml._build_owner_identity

    def capture(*, instance_id: str | None) -> dict[str, object]:
        recorded.append(instance_id)
        return real_build(instance_id=instance_id)

    monkeypatch.setattr(ml, "_build_owner_identity", capture)

    lease = acquire_mkdir_lock(lock_path)
    assert lease.instance_id is None
    assert _recorded_instance_id(lock_path) is None
    assert lease.release() is True

    monkeypatch.setenv(LOCK_INSTANCE_ID_ENV, "env-pod-0")
    lease = acquire_mkdir_lock(lock_path)
    assert lease.instance_id == "env-pod-0"
    assert _recorded_instance_id(lock_path) == "env-pod-0"
    # The handle's release records the id of its acquisition, whatever the environment says
    # by then.
    monkeypatch.setenv(LOCK_INSTANCE_ID_ENV, "changed-later")
    recorded.clear()
    assert lease.release() is True
    assert recorded == ["env-pod-0"]

    lease = acquire_mkdir_lock(lock_path, instance_id="arg-pod-0")
    assert lease.instance_id == "arg-pod-0"
    assert _recorded_instance_id(lock_path) == "arg-pod-0"
    assert lease.release() is True

    with mkdir_lock(lock_path, instance_id="ctx-pod-0") as held:
        assert held.instance_id == "ctx-pod-0"
        assert _recorded_instance_id(lock_path) == "ctx-pod-0"
        token = held.token
        held_lease = held
    assert held_lease.released

    # The operator release records the argument, else the environment, in its guard.
    for argument, expected in [("operator-arg", "operator-arg"), (None, "changed-later")]:
        lease = acquire_mkdir_lock(lock_path)
        recorded.clear()
        assert release_mkdir_lock(lock_path, token=lease.token, instance_id=argument) is True
        assert recorded == [expected]

    monkeypatch.setenv(LOCK_INSTANCE_ID_ENV, "")
    with mkdir_lock(lock_path) as held:
        assert held.instance_id is None
        assert _recorded_instance_id(lock_path) is None
    assert token
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "x" * 256,
        "line\nbreak",
        "bell\x07",
        "bidi\u202eoverride",
        "sep\u2028x",
        42,
        " ",
        "\u3000",
        " \u00a0 ",
        "$(POD_NAME)/worker",
        "web-${HOSTNAME}",
    ],
)
def test_invalid_instance_id_raises_before_anything_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: object
) -> None:
    """An invalid id is a `ValueError` at call time, never silently recorded as none."""
    lock_path = tmp_path / "bad_id.lock"
    with pytest.raises(ValueError, match="invalid instance_id"):
        acquire_mkdir_lock(lock_path, instance_id=cast(str, bad))
    with (
        pytest.raises(ValueError, match="invalid instance_id"),
        mkdir_lock(lock_path, instance_id=cast(str, bad)),
    ):
        pass
    with pytest.raises(ValueError, match="invalid instance_id"):
        release_mkdir_lock(lock_path, token=_tok("bad-id"), instance_id=cast(str, bad))
    assert list(tmp_path.iterdir()) == []
    if isinstance(bad, str) and bad:
        monkeypatch.setenv(LOCK_INSTANCE_ID_ENV, bad)
        with pytest.raises(ValueError, match=re.escape(f"invalid ${LOCK_INSTANCE_ID_ENV}")):
            acquire_mkdir_lock(lock_path)
        assert list(tmp_path.iterdir()) == []


def test_instance_id_rejects_only_blank_values_and_unexpanded_references(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A value that rendered blank, or that kept a Kubernetes `$(NAME)` or shell `${NAME}`
    reference unexpanded, would be shared by every replica: it raises, naming the reason
    and the source. Other dollar signs and inner spaces are ordinary text, recorded as given.
    """
    lock_path = tmp_path / "rendered.lock"
    for bad, reason in [
        ("\u3000", "must not be blank"),
        ("$(POD_NAME)/worker", "unexpanded reference $(POD_NAME)"),
        ("pipeline-${RUN_DATE}", "unexpanded reference ${RUN_DATE}"),
    ]:
        with pytest.raises(ValueError, match=re.escape(reason)):
            acquire_mkdir_lock(lock_path, instance_id=bad)
        monkeypatch.setenv(LOCK_INSTANCE_ID_ENV, bad)
        with pytest.raises(ValueError, match=re.escape(f"invalid ${LOCK_INSTANCE_ID_ENV}")):
            acquire_mkdir_lock(lock_path)
        monkeypatch.delenv(LOCK_INSTANCE_ID_ENV)
    for good in ["$", "$5", "cost$(", "${}", "$(1st)", "$POD_NAME", "web 0", " web-0 ", "Ünïcode"]:
        with mkdir_lock(lock_path, instance_id=good) as held:
            assert held.instance_id == good
            assert _recorded_instance_id(lock_path) == good
    assert list(tmp_path.iterdir()) == []


def test_instance_id_round_trips_through_the_records(tmp_path: Path) -> None:
    """Writers record `owner.instance_id` as given; readers require the key, text or null."""
    lock_path = tmp_path / "roundtrip_id.lock"
    for instance_id in ["web-0", "pod/container with spaces", "\u00e9t\u00e9-\u4f8b", "z" * 255]:
        lease = acquire_mkdir_lock(lock_path, instance_id=instance_id)
        info = ml._parse_lock_info((lock_path / LOCK_INFO_FILE_NAME).read_bytes())
        assert info is not None
        assert cast("dict[str, object]", info["owner"])["instance_id"] == instance_id
        guard_path = ml._publish_reclaim_guard(
            lock_path, lease.token, instance_id=instance_id, raise_on_error=True
        )
        assert guard_path is not None
        try:
            status, guard = ml._read_reclaim_guard_file(guard_path)
            assert status == "ok" and guard is not None
            assert cast("dict[str, object]", guard["owner"])["instance_id"] == instance_id
        finally:
            ml._unlink_reclaim_guard(guard_path)
        assert lease.release() is True

    owner = ml._build_owner_identity(instance_id=None)
    assert owner["instance_id"] is None
    assert ml._validate_owner(owner) is not None
    missing = {k: v for k, v in owner.items() if k != "instance_id"}
    assert ml._validate_owner(missing) is None
    for bad in ["", "x" * 256, "a\nb", 7, ["web-0"]]:
        assert ml._validate_owner({**owner, "instance_id": bad}) is None, bad
    # A record without the key is unexpected: never reclaimed, even with a dead owner.
    record = _dead_owner_record(_tok("no-instance-key"), lock_name=lock_path.name)
    del cast("dict[str, object]", record["owner"])["instance_id"]
    _write_owner_record(lock_path, record)
    assert ml._inspect_lock_path(lock_path).kind == "unexpected"
    with pytest.raises(LockTimeoutError, match="invalid owner"):
        acquire_mkdir_lock(lock_path, timeout=0.0)


def _restarted_container(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make this process look like a container restarted into a new PID namespace."""

    def new_pidns(**_kwargs: bool) -> str:
        return _PIDNS_NOW

    monkeypatch.setattr(ml, "_local_pidns", new_pidns)


def test_instance_id_reclaims_a_holder_of_an_earlier_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A dead holder recorded under this id in another PID namespace, on another node, is
    reclaimed with `reclaim_dead=True` only; other ids, a missing id, and
    `reclaim_dead=False` leave it for an operator. Its guards follow the same judge.
    """
    _restarted_container(monkeypatch)
    lock_path = tmp_path / "pod.lock"
    earlier_run = {
        "host": "web-0.node-a.example",
        "machine_id": "f" * 32,
        "pidns": _CONTAINER_PIDNS,
        "instance_id": "web-0",
    }
    recorded: list[object] = []
    real_build = ml._build_owner_identity

    def capture(*, instance_id: str | None) -> dict[str, object]:
        recorded.append(instance_id)
        return real_build(instance_id=instance_id)

    monkeypatch.setattr(ml, "_build_owner_identity", capture)
    for label, kwargs, expected, state in [
        ("other-id", {"instance_id": "web-1"}, "cannot prove", "unknown"),
        ("no-id", {}, "cannot prove", "unknown"),
        (
            "no-reclaim",
            {"instance_id": "web-0", "reclaim_dead": False},
            "reclaim_dead=False",
            "dead",
        ),
    ]:
        _write_owner_record(
            lock_path,
            _dead_owner_record(
                _tok(f"earlier-run-{label}"), lock_name=lock_path.name, owner_overrides=earlier_run
            ),
        )
        with pytest.raises(LockTimeoutError, match=expected) as exc_info:
            acquire_mkdir_lock(lock_path, timeout=0.0, **cast("dict[str, Any]", kwargs))
        assert exc_info.value.holder_state == state, label
        assert _operator_release(lock_path) is True

    _write_owner_record(
        lock_path,
        _dead_owner_record(
            _tok("earlier-run"), lock_name=lock_path.name, owner_overrides=earlier_run
        ),
    )
    recorded.clear()
    lease = acquire_mkdir_lock(lock_path, timeout=0.0, instance_id="web-0")
    # The stage, the quarantine guard, and the new record all carry this run's id.
    assert recorded and set(recorded) == {"web-0"}
    assert lease.release() is True

    # Guards: one left by the earlier run blocks its tombstone under `reclaim_dead=False`
    # and is pruned with the default, like a dead guard of the default rules.
    guard_lock = tmp_path / "pod-guards.lock"
    locktmp = _locktmp(guard_lock)
    locktmp.mkdir()
    target = _tok("earlier-run-guard-target")
    guard = locktmp / f"guard-{ml._new_lock_token()}"
    guard.write_text(
        json.dumps(
            _dead_guard_record(target, lock_name=guard_lock.name, owner_overrides=earlier_run)
        ),
        encoding="utf-8",
    )
    tombstone = locktmp / f"stale-{target}"
    _write_owner_record(tombstone, _dead_owner_record(target, lock_name=guard_lock.name))
    aged = time.time() - 10_000
    for entry in (tombstone / LOCK_INFO_FILE_NAME, tombstone, guard):
        os.utime(entry, (aged, aged))
    for kwargs in [{"instance_id": "web-1"}, {"instance_id": "web-0", "reclaim_dead": False}]:
        with mkdir_lock(guard_lock, timeout=0.0, **cast("dict[str, Any]", kwargs)):
            pass
        assert guard.is_file()
        assert tombstone.is_dir()
    with mkdir_lock(guard_lock, timeout=0.0, instance_id="web-0"):
        pass
    assert not guard_lock.exists()
    assert not locktmp.exists()


def test_a_duplicated_instance_id_takes_a_live_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The documented failure of the contract: two live runs share an id (here, in two PID
    namespaces), so the second takes the first's live lock, and the first finds it lost.
    Without the id, the second waits.
    """
    lock_path = tmp_path / "duplicated.lock"

    def in_pidns(value: str) -> Callable[..., str]:
        def pidns(**_kwargs: bool) -> str:
            return value

        return pidns

    # Explicit namespaces, so the two runs differ on every platform (macOS and Windows
    # record no PID namespace of their own).
    monkeypatch.setattr(ml, "_local_pidns", in_pidns(_CONTAINER_PIDNS))
    holder = acquire_mkdir_lock(lock_path, instance_id="replica")
    monkeypatch.setattr(ml, "_local_pidns", in_pidns(_PIDNS_NOW))
    with pytest.raises(LockTimeoutError):
        acquire_mkdir_lock(lock_path, timeout=0.0)
    second = acquire_mkdir_lock(lock_path, timeout=0.0, instance_id="replica")
    monkeypatch.setattr(ml, "_local_pidns", in_pidns(_CONTAINER_PIDNS))
    assert holder.release() is False
    monkeypatch.setattr(ml, "_local_pidns", in_pidns(_PIDNS_NOW))
    assert second.release() is True
    assert not lock_path.exists()
