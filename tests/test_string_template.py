import dataclasses
import pickle
from datetime import date, datetime, time
from decimal import Decimal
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
    with pytest.raises(ValueError, match="Invalid allowed field name"):
        StringTemplate("{foo}", ["foo.bar"])
    with pytest.raises(ValueError, match="Invalid template"):
        StringTemplate("{unclosed", ["unclosed"])
    with pytest.raises(ValueError, match="Unknown conversion specifier"):
        StringTemplate("{name!x}", ["name"])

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


def test_string_template_nested_formats_and_sample_types():
    # Python's Formatter supports at most one nested replacement level inside format_spec.
    with pytest.raises(ValueError, match="Max string recursion exceeded"):
        StringTemplate("{x:{width:{precision}}}", ["x", "width", "precision"])
    with pytest.raises(ValueError, match="Invalid template"):
        StringTemplate("{x:{width}d}", [("x", str), ("width", int)])

    dyn_float = StringTemplate("{x:{width}.{prec}f}", [("x", float), ("width", int), ("prec", int)])
    assert dyn_float.format(x=3.14159, width=8, prec=2) == "    3.14"

    dyn_str = StringTemplate("{x:{width}}", ["x", ("width", int)])
    assert dyn_str.format(x="hi", width=5) == "hi   "

    # Dynamic str/untyped align, sign, and fill tokens validate cleanly.
    dyn_sign = StringTemplate("{x:{sign}#x}", [("x", int), ("sign", str)])
    assert dyn_sign.format(x=255, sign="+") == "+0xff"
    dyn_align = StringTemplate("{x:*{align}10}", ["x", "align"])
    assert dyn_align.format(x="hi", align="^") == "****hi****"
    dyn_fill = StringTemplate("{x:{fill}{align}#10x}", [("x", int), ("fill", str), ("align", str)])
    assert dyn_fill.format(x=15, fill="0", align=">") == "00000000xf"

    # Built-in sample types validate static specs without constructing unknown user types.
    rich = StringTemplate(
        "{flag:d} {amt:.2f} {d:%Y-%m-%d} {t:%H:%M} {dt:%Y-%m-%d} {path}",
        [
            ("flag", bool),
            ("amt", Decimal),
            ("d", date),
            ("t", time),
            ("dt", datetime),
            ("path", Path),
        ],
    )
    assert (
        rich.format(
            flag=True,
            amt=Decimal("12.5"),
            d=date(2026, 5, 1),
            t=time(9, 30),
            dt=datetime(2026, 5, 1),
            path=Path("a.txt"),
        )
        == "1 12.50 2026-05-01 09:30 2026-05-01 a.txt"
    )

    class NeverConstruct:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("StringTemplate must not invoke unknown type constructors")

    StringTemplate("{x:{w}}", [("x", NeverConstruct), ("w", int)])
    StringTemplate("{x:{w}}", ["x", ("w", NeverConstruct)])


def test_string_template_frozen_strict_and_serialization():
    fields = ["name"]
    strict_tpl = StringTemplate("{name}", fields, strict=True)
    fields.append("injected")
    assert hash(strict_tpl) == hash(StringTemplate("{name}", ("name",), strict=True))
    with pytest.raises(ValueError, match="Unexpected keyword arguments: alpha, zeta"):
        strict_tpl.format(name="Alice", zeta=1, alpha=2)

    # Derived state stays out of dataclass serialization (asdict and pickle round-trip).
    typed = StringTemplate("{count:3d}", [("count", int)], strict=True)
    as_dict = dataclasses.asdict(typed)
    assert set(as_dict.keys()) == {"template", "allowed_fields", "strict"}
    assert StringTemplate(**as_dict) == typed
    unpickled = pickle.loads(pickle.dumps(typed))
    assert unpickled == typed
    assert unpickled.format(count=7) == "  7"

    # Trusted v3.1.0 pickled state (list allowed_fields, no cache attr) restores and revalidates.
    v310 = StringTemplate.__new__(StringTemplate)
    v310.__setstate__({"template": "Hi {name}", "allowed_fields": ["name"], "strict": False})
    assert v310.allowed_fields == ("name",)
    assert hash(v310) == hash(StringTemplate("Hi {name}", ("name",)))
    assert v310.format(name="Ada") == "Hi Ada"
    with pytest.raises(ValueError):
        bad_state = StringTemplate.__new__(StringTemplate)
        bad_state.__setstate__(
            {"template": "{name.__class__}", "allowed_fields": ["name"], "strict": False}
        )

    # Conversion specifiers (!r/!s/!a) produce str before format_spec runs.
    conv_tpl = StringTemplate("{count!r:10s}", [("count", int)])
    assert conv_tpl.format(count=42) == "42        "
    with pytest.raises(ValueError, match="Invalid template"):
        StringTemplate("{count!r:d}", [("count", int)])
    with pytest.raises(ValueError, match="Invalid type for allowed field"):
        StringTemplate("{x}", [("x", cast(Any, "not_a_type"))])
