import pytest

from strif import Insertion, Replacement, insert_multiple, replace_multiple


def test_insert_multiple():
    assert insert_multiple("hello world", [Insertion(offset=5, text=",")]) == "hello, world"
    assert (
        insert_multiple("hello world", [Insertion(11, " End"), Insertion(0, "Start ")])
        == "Start hello world End"
    )
    # Out-of-bounds offsets clamp; negative offsets index from end; plain tuples work.
    assert insert_multiple("short", [Insertion(10, " end")]) == "short end"
    assert insert_multiple("negative test", [Insertion(-1, "ss")]) == "negative tessst"
    assert insert_multiple("hello", [(0, "A"), (-1, "B")]) == "AhellBo"
    assert insert_multiple("abc", [Insertion(-100, "X")]) == "Xabc"
    # Same-offset insertions preserve input order.
    assert insert_multiple("ab", [(1, "1"), (1, "2")]) == "a12b"
    assert insert_multiple("no change", []) == "no change"


def test_replace_multiple():
    assert (
        replace_multiple(
            "The quick brown fox",
            [Replacement(start=16, end=19, text="dog"), Replacement(4, 9, "slow")],
        )
        == "The slow brown dog"
    )
    assert (
        replace_multiple("short text", [Replacement(5, 10, " longer text")]) == "short longer text"
    )
    # Zero-width insertion adjacent to a replacement at the same offset is order-independent.
    assert replace_multiple("abcdef", [(2, 4, "B"), (2, 2, "A")]) == "abABef"
    assert replace_multiple("abcdef", [(2, 2, "A"), (2, 4, "B")]) == "abABef"
    assert replace_multiple("no change", []) == "no change"


def test_replace_multiple_rejects_invalid_ranges():
    with pytest.raises(ValueError):
        replace_multiple("overlap test", [Replacement(0, 6, "start"), Replacement(5, 10, "end")])
    with pytest.raises(ValueError):
        replace_multiple("abcdef", [Replacement(5, 2, "X")])
    with pytest.raises(ValueError):
        replace_multiple("abcdef", [Replacement(1, -1, "X")])
