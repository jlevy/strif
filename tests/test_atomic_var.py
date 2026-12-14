import threading
from dataclasses import dataclass

import pytest

from strif import AtomicVar
from strif.atomic_var import value_is_immutable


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
    assert value_is_immutable(0)
    assert value_is_immutable("x")
    assert value_is_immutable((1, (2, 3)))
    assert not value_is_immutable(([1],))
    assert not value_is_immutable([1, 2])
    assert not value_is_immutable({})

    @dataclass(frozen=True)
    class Frozen:
        x: int

    @dataclass
    class Mutable:
        x: int

    assert value_is_immutable(Frozen(1))
    assert not value_is_immutable(Mutable(1))

    with pytest.raises(ValueError):
        with AtomicVar(0).updates():
            pass

    # Dynamic immutability supports lazy None -> mutable initialization.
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

    # str() holds the lock so readers never see torn mutable state.
    class Pair:
        def __init__(self) -> None:
            self.a: int = 0
            self.b: int = 0

        def __str__(self) -> str:
            return f"({self.a},{self.b})"

    pair_var = AtomicVar(Pair())
    stop = threading.Event()
    torn: list[str] = []

    def writer() -> None:
        for i in range(500):
            with pair_var.updates() as p:
                p.a = i
                p.b = -i
        stop.set()

    def reader() -> None:
        while not stop.is_set():
            a_str, b_str = str(pair_var).strip("()").split(",")
            if int(a_str) + int(b_str) != 0:
                torn.append(f"({a_str},{b_str})")

    wt = threading.Thread(target=writer)
    rt = threading.Thread(target=reader)
    wt.start()
    rt.start()
    wt.join(timeout=10)
    rt.join(timeout=10)
    assert not wt.is_alive() and not rt.is_alive()
    assert torn == []
