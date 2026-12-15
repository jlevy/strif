import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from strif import AtomicVar


def test_atomic_var_set_swap_update_and_format():
    var = AtomicVar(0)
    var.set(5)
    assert var.value == 5
    assert str(var) == "5"
    assert repr(var) == "AtomicVar(5)"
    assert var.swap(10) == 5
    assert var.value == 10
    assert var.update(lambda x: x + 1) == 11

    # Reentrant RLock permits reading inside update() and lock blocks.
    with var.lock:
        assert var.value == 11
        var.set(12)
    assert var.value == 12

    # In-place mutation returning None preserves the mutated reference.
    lst = AtomicVar([1, 2])
    assert lst.update(lambda x: x.append(3)) == [1, 2, 3]


def test_atomic_var_copy_independence():
    var = AtomicVar([[1], [2]])
    shallow = var.copy()
    deep = var.deepcopy()
    var.value[0].append(99)
    assert shallow[0] == [1, 99]
    assert deep[0] == [1]


def test_atomic_var_updates_and_immutability():
    assert AtomicVar(0).is_immutable
    assert AtomicVar("x").is_immutable
    assert AtomicVar((1, (2, 3))).is_immutable
    assert not AtomicVar(([1],)).is_immutable
    assert not AtomicVar([1, 2]).is_immutable
    assert not AtomicVar({"a": 1}).is_immutable

    @dataclass(frozen=True)
    class Frozen:
        x: int

    @dataclass
    class Mutable:
        x: int

    assert AtomicVar(Frozen(1)).is_immutable
    assert not AtomicVar(Mutable(1)).is_immutable

    with pytest.raises(ValueError):
        with AtomicVar(0).updates():
            pass

    # Explicit assignment to is_immutable overrides dynamic inference across set() calls.
    override_var: AtomicVar[list[int]] = AtomicVar([])
    override_var.is_immutable = True
    assert override_var.is_immutable is True
    override_var.set([1])
    assert override_var.is_immutable is True
    with pytest.raises(ValueError):
        with override_var.updates():
            pass
    override_var.is_immutable = False
    assert override_var.is_immutable is False
    with override_var.updates() as nums:
        nums.append(2)
    assert override_var.value == [1, 2]

    # Without an explicit override, immutability tracks dynamically across set() calls.
    lazy_var: AtomicVar[list[str] | None] = AtomicVar(None)
    assert lazy_var.is_immutable
    assert not lazy_var
    lazy_var.set(["a"])
    assert not lazy_var.is_immutable
    assert lazy_var
    with lazy_var.updates() as items:
        assert items is not None
        items.append("b")
    assert lazy_var.value == ["a", "b"]
    lazy_var.set(None)
    assert lazy_var.is_immutable


def test_atomic_var_concurrent_updates_and_locked_str():
    var = AtomicVar(0)
    threads_count = 10
    increments = 1000

    def inc_worker() -> None:
        for _ in range(increments):
            var.update(lambda x: x + 1)

    threads = [threading.Thread(target=inc_worker) for _ in range(threads_count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
        assert not t.is_alive()
    assert var.value == threads_count * increments

    # str(), repr(), and bool() must hold var.lock for the duration of value inspection.
    def assert_locked_read(op: Callable[[Any], Any]) -> None:
        entered = threading.Event()
        release = threading.Event()
        errors: list[BaseException] = []

        class Pair:
            def _wait(self) -> None:
                entered.set()
                assert release.wait(timeout=5), f"{op.__name__} timed out waiting for release"

            def __str__(self) -> str:
                self._wait()
                return "(0,0)"

            def __repr__(self) -> str:
                self._wait()
                return "Pair()"

            def __bool__(self) -> bool:
                self._wait()
                return True

        pair_var = AtomicVar(Pair())

        def reader() -> None:
            try:
                op(pair_var)
            except BaseException as exc:
                errors.append(exc)

        rt = threading.Thread(target=reader)
        rt.start()
        try:
            assert entered.wait(timeout=5), f"{op.__name__} never entered under lock"
            acquired_during = pair_var.lock.acquire(blocking=False)
            if acquired_during:
                pair_var.lock.release()
            assert not acquired_during
        finally:
            release.set()
            rt.join(timeout=5)

        assert not rt.is_alive()
        if errors:
            raise errors[0]

        acquired_after = pair_var.lock.acquire(blocking=False)
        try:
            assert acquired_after
        finally:
            if acquired_after:
                pair_var.lock.release()

    for op in (str, repr, bool):
        assert_locked_read(op)
