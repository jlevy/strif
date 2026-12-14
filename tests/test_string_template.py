from datetime import datetime
from pathlib import Path
from typing import Any, cast

import pytest

from strif import StringTemplate


def test_string_template_core_and_typing():
    t = StringTemplate("{name} is {age} years old", ["name", "age"])
    assert t.format(name="Alice", age=30) == "Alice is 30 years old"

    typed = StringTemplate("{count:3d}@{price:.2f}", [("count", int), ("price", float)])
    assert typed.format(count=10, price=19.99) == " 10@19.99"

    with pytest.raises(ValueError, match="Template must be a string"):
        StringTemplate(cast(Any, 123), [])
    with pytest.raises(ValueError, match="Template contains unsupported variable: 'age'"):
        StringTemplate("{name} {age}", ["name"])
    with pytest.raises(ValueError, match="forgot to provide a type"):
        StringTemplate("{count:d}", ["count"])

    with pytest.raises(
        ValueError, match=r"Invalid type for 'count': expected int but got 'not an int' \(str\)"
    ):
        typed.format(count="not an int", price=1.0)
    with pytest.raises(ValueError, match="expected int"):
        typed.format(count=True, price=1.0)

    assert not StringTemplate("", [])
    assert StringTemplate("not empty", [])


def test_string_template_blocks_traversal_and_positional():
    for bad in (
        "{name.__class__.__mro__}",
        "{name[0]}",
        "{name:{width.__class__}}",
        "{}",
        "{0}",
    ):
        with pytest.raises(ValueError):
            StringTemplate(bad, ["name", "width"])


def test_string_template_types_frozen_and_strict():
    dt_tpl = StringTemplate("{dt:%Y-%m-%d} {path}", [("dt", datetime), ("path", Path)])
    assert dt_tpl.format(dt=datetime(2026, 5, 1), path=Path("a.txt")) == "2026-05-01 a.txt"

    fields = ["name"]
    strict_tpl = StringTemplate("{name}", fields, strict=True)
    fields.append("injected")
    assert hash(strict_tpl) == hash(StringTemplate("{name}", ("name",), strict=True))
    with pytest.raises(ValueError, match="Unexpected keyword arguments: alpha, zeta"):
        strict_tpl.format(name="Alice", zeta=1, alpha=2)

    # Conversion specifiers (!r/!s/!a) produce str before format_spec runs.
    conv_tpl = StringTemplate("{count!r:10s}", [("count", int)])
    assert conv_tpl.format(count=42) == "42        "
    with pytest.raises(ValueError, match="Invalid template"):
        StringTemplate("{count!r:d}", [("count", int)])
    with pytest.raises(ValueError, match="Invalid type for allowed field"):
        StringTemplate("{x}", [("x", cast(Any, "not_a_type"))])
