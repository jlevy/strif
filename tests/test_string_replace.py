import pytest

from strif.string_replace import Insertion, Replacement, insert_multiple, replace_multiple


def test_named_tuple_fields_and_positional_compat():
    # NamedTuple gives named access while staying tuple-compatible, so both the named
    # and positional/unpacking APIs must work.
    ins = Insertion(offset=5, text=",")
    assert ins.offset == 5 and ins.text == ","
    assert ins == (5, ",")

    start, end, text = Replacement(0, 3, "x")
    assert (start, end, text) == (0, 3, "x")


def test_insert_multiple():
    assert insert_multiple("hello world", [Insertion(5, ",")]) == "hello, world"
    assert (
        insert_multiple("hello world", [Insertion(0, "Start "), Insertion(11, " End")])
        == "Start hello world End"
    )
    # Out-of-bounds offset clamps to the end.
    assert insert_multiple("short", [Insertion(10, " end")]) == "short end"
    # Negative offset indexes from the end.
    assert insert_multiple("negative test", [Insertion(-1, "ss")]) == "negative tessst"
    # Mixed positive and negative offsets must not duplicate text.
    assert insert_multiple("hello", [(0, "A"), (-1, "B")]) == "AhellBo"
    assert insert_multiple("abc", [Insertion(-100, "X")]) == "Xabc"
    assert insert_multiple("no change", []) == "no change"


def test_replace_multiple():
    assert (
        replace_multiple(
            "The quick brown fox", [Replacement(4, 9, "slow"), Replacement(16, 19, "dog")]
        )
        == "The slow brown dog"
    )
    # Out-of-bounds end clamps to the end.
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
