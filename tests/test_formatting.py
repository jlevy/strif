import shlex
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, cast

import pytest

from strif import (
    abbrev_list,
    abbrev_str,
    ensure_bytes,
    ensure_str,
    is_quotable,
    is_truthy,
    lenb,
    quote_if_needed,
    single_line,
)


def test_quote_if_needed():
    assert is_quotable("") is True
    assert is_quotable("foo") is False
    assert is_quotable("~/my/path/file.txt") is False
    assert is_quotable("foo bar") is True

    assert quote_if_needed("foo") == "foo"
    assert quote_if_needed("item_3") == "item_3"
    assert quote_if_needed("foo bar") == "'foo bar'"
    assert quote_if_needed("!foo") == "'!foo'"
    assert quote_if_needed("") == "''"
    assert quote_if_needed(None) == "None"
    assert quote_if_needed(0, quote=shlex.quote) == "0"
    assert quote_if_needed(False, to_str=lambda _: "NO") == "NO"
    assert quote_if_needed(Path("file.txt")) == "file.txt"
    assert quote_if_needed(Path("my file.txt")) == "'my file.txt'"
    assert quote_if_needed("it's a string") == '"it\'s a string"'
    assert quote_if_needed("~/my/path/file.txt") == "~/my/path/file.txt"


def test_abbrev_str_and_list():
    assert abbrev_str("short text") == "short text"
    assert abbrev_str("") == ""
    assert abbrev_str("a" * 100, max_len=10) == "aaaaaaaaa…"
    assert abbrev_str("hello world", max_len=8) == "hello w…"
    assert abbrev_str("hello", max_len=None) == "hello"
    assert abbrev_str("hello", max_len=0) == "hello"
    assert abbrev_str("hello", max_len=1) == "h"
    with pytest.raises(ValueError):
        abbrev_str("hello", max_len=-1)

    assert abbrev_list([]) == "[]"
    assert abbrev_list(("a", "b", "c")) == "a, b, c"
    assert abbrev_list(["a" * 50, "b"], item_max_len=10) == "aaaaaaaaa…, b"
    assert abbrev_list(["a" * 50, "b", "c"], max_items=2, item_max_len=10, indicator="...") == (
        "aaaaaaa..., b, ..."
    )
    assert abbrev_list(list(range(12)), max_items=3) == "0, 1, 2, …"
    assert abbrev_list(["a", "b"], joiner=" | ") == "a | b"
    with pytest.raises(ValueError):
        abbrev_list(["a"], max_items=-1)


def test_single_line_and_lenb():
    assert single_line("hello\nworld") == "hello world"
    assert single_line("  spaces  \t tabs  \n newlines  ") == "spaces tabs newlines"
    assert single_line("\n\n\n") == ""

    assert lenb("hello") == 5
    assert lenb("👋") == 4
    assert lenb("café", encoding="utf-8") == 5
    assert lenb("café", encoding="latin-1") == 4


def test_is_truthy():
    for val in (
        True,
        "true",
        "yes",
        "1",
        "on",
        "y",
        "True",
        "  YES  ",
        1,
        3.14,
        Decimal("0.5"),
        Fraction(1, 2),
        [1],
        {"a": 1},
    ):
        assert is_truthy(val) is True

    falsy_values: tuple[Any, ...] = (
        None,
        False,
        "false",
        "no",
        "0",
        "off",
        "n",
        "",
        "   ",
        0,
        0.0,
        Decimal("0"),
        Fraction(0, 1),
        [],
        {},
    )
    for val in falsy_values:
        assert is_truthy(val) is False

    # Binary buffers are excluded from Sized under strict=True and fall back to bool() when non-strict.
    binary_cases: tuple[tuple[Any, bool], ...] = (
        (b"", False),
        (b"false", True),
        (bytearray(), False),
        (bytearray(b"0"), True),
        (memoryview(b""), False),
        (memoryview(b"false"), True),
    )
    for buf, expected_non_strict in binary_cases:
        with pytest.raises(ValueError):
            is_truthy(buf, strict=True)
        assert is_truthy(buf, strict=False) is expected_non_strict

    for bad in (object(), "  NOPE  "):
        with pytest.raises(ValueError):
            is_truthy(bad, strict=True)
    with pytest.raises(ValueError, match="'  NOPE  '"):
        is_truthy("  NOPE  ")
    assert is_truthy(object(), strict=False) is True


def test_ensure_str():
    class MyStr(str):
        pass

    my_str = MyStr("café")
    assert ensure_str(my_str, encoding="ascii") is my_str
    assert ensure_str("hello") == "hello"
    assert ensure_str("") == ""
    assert ensure_str(b"hello") == "hello"
    assert ensure_str(b"") == ""
    assert ensure_str("café".encode()) == "café"
    assert ensure_str(bytearray(b"hello")) == "hello"
    assert ensure_str(memoryview(b"hello")) == "hello"
    # Non-contiguous strided memoryview must decode without BufferError.
    assert ensure_str(memoryview(b"h_e_l_l_o")[::2]) == "hello"
    assert ensure_str(ensure_str(b"hello")) == "hello"
    assert ensure_str("café".encode("latin-1"), encoding="latin-1") == "café"

    invalid_utf8 = b"\xff\xfe"
    with pytest.raises(UnicodeDecodeError):
        ensure_str(invalid_utf8)
    assert ensure_str(invalid_utf8, errors="replace") == "\ufffd\ufffd"
    assert ensure_str(invalid_utf8, errors="ignore") == ""

    with pytest.raises(LookupError):
        ensure_str(b"hello", encoding="")
    with pytest.raises(LookupError):
        ensure_str(invalid_utf8, errors="")

    for bad in (123, None, Path("foo")):
        with pytest.raises(TypeError, match="Expected str, bytes, bytearray, or memoryview"):
            ensure_str(cast(Any, bad))


def test_ensure_bytes():
    class MyBytes(bytes):
        pass

    my_bytes = MyBytes(b"hi")
    assert ensure_bytes(my_bytes) is my_bytes
    assert ensure_bytes(b"hello") == b"hello"
    assert ensure_bytes(b"") == b""
    assert ensure_bytes("hello") == b"hello"
    assert ensure_bytes("") == b""
    assert ensure_bytes("café") == "café".encode()
    assert ensure_bytes(ensure_bytes("hello")) == b"hello"
    assert ensure_bytes("café", encoding="latin-1") == "café".encode("latin-1")

    # Mutable buffers must be copied into immutable bytes.
    ba = bytearray(b"hello")
    from_ba = ensure_bytes(ba)
    assert type(from_ba) is bytes and from_ba == b"hello"
    ba[0] = ord("H")
    assert from_ba == b"hello"

    mv_res = ensure_bytes(memoryview(b"h_i")[::2])
    assert type(mv_res) is bytes and mv_res == b"hi"

    with pytest.raises(UnicodeEncodeError):
        ensure_bytes("testé ☕", encoding="ascii")
    assert ensure_bytes("testé ☕", encoding="ascii", errors="replace") == b"test? ?"
    assert ensure_bytes("testé ☕", encoding="ascii", errors="ignore") == b"test "

    with pytest.raises(LookupError):
        ensure_bytes("hello", encoding="")
    with pytest.raises(LookupError):
        ensure_bytes("testé ☕", encoding="ascii", errors="")

    for bad in (123, None, Path("foo")):
        with pytest.raises(TypeError, match="Expected str, bytes, bytearray, or memoryview"):
            ensure_bytes(cast(Any, bad))
