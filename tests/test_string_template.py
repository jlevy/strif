import base64
import copy
import dataclasses
import pickle
import re
import sys
from dataclasses import InitVar, dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, cast, final

import pytest

import strif.string_template as string_template_mod
from strif import StringTemplate

_SAMPLE_DT = datetime(2026, 5, 1)


@dataclass(frozen=True)
class _PrefixedTemplate(StringTemplate):
    def __post_init__(self) -> None:
        object.__setattr__(self, "template", "[app] " + self.template)
        super().__post_init__()


@dataclass(frozen=True)
class _WithInitVarTemplate(StringTemplate):
    prefix: InitVar[str] = ""

    def __post_init__(self, prefix: str) -> None:
        object.__setattr__(self, "template", prefix + self.template)
        super().__post_init__()


@final
class _SlottedTemplate(StringTemplate):
    __slots__ = ("tag",)
    tag: str  # pyright: ignore[reportUninitializedInstanceVariable]

    def __init__(
        self, template: str, allowed_fields: list[str], strict: bool = False, tag: str = "v1"
    ) -> None:
        object.__setattr__(self, "tag", tag)
        super().__init__(template, allowed_fields, strict)


def _pickle_round_trip(obj: StringTemplate) -> StringTemplate:
    return cast(StringTemplate, pickle.loads(pickle.dumps(obj)))


def test_string_template_core_typing_and_sample_types() -> None:
    t = StringTemplate("{name} is {age} years old", ["name", "age"])
    assert t.format(name="Alice", age=30) == "Alice is 30 years old"

    typed = StringTemplate("{count:3d}@{price:.2f}", [("count", int), ("price", float)])
    assert typed.format(count=10, price=19.99) == " 10@19.99"

    # Non-decimal Unicode digits like superscript '²' are valid keyword names in str.format.
    assert StringTemplate("{²}", ["²"]).format(**{"²": "ok"}) == "ok"

    # Conversion specifiers (!r/!s/!a) produce str before format_spec runs.
    assert StringTemplate("{count!r:10s}", [("count", int)]).format(count=42) == "42        "

    # Built-in sample types validate static specs without constructing unknown user types.
    rich_vals: dict[str, object] = {
        "flag": True,
        "amt": Decimal("12.5"),
        "d": date(2026, 5, 1),
        "t": time(9, 30),
        "dt": _SAMPLE_DT,
        "path": Path("a.txt"),
    }
    rich = StringTemplate(
        "{flag:d} {amt:.2f} {d:%Y-%m-%d} {t:%H:%M} {dt:%Y-%m-%d} {path}",
        [(k, Path if k == "path" else type(v)) for k, v in rich_vals.items()],
    )
    assert rich.format(**rich_vals) == "1 12.50 2026-05-01 09:30 2026-05-01 a.txt"

    class NeverConstruct:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("StringTemplate must not invoke unknown type constructors")

    StringTemplate("{x:{w}}", [("x", NeverConstruct), ("w", int)])
    StringTemplate("{x:{w}}", ["x", ("w", NeverConstruct)])

    # H5: Unhashable field types (metaclass setting __hash__ = None) still work in format().
    class UnhashableMeta(type):
        __hash__: Any = None

    class UnhashableStr(str, metaclass=UnhashableMeta):
        pass

    uh = StringTemplate("{x}", [("x", UnhashableStr)])
    assert uh.format(x=UnhashableStr("value")) == "value"

    with pytest.raises(
        ValueError, match=r"Invalid type for 'count': expected int but got 'not an int' \(str\)"
    ):
        typed.format(count="not an int", price=1.0)
    with pytest.raises(ValueError, match="expected int"):
        typed.format(count=True, price=1.0)

    assert not StringTemplate("", [])
    assert StringTemplate("not empty", [])


@pytest.mark.parametrize(
    ("template", "fields", "match"),
    [
        # Core template, allowed_fields, conversion, traversal, positional, and recursion checks.
        (cast(Any, 123), [], "Template must be a string"),
        ("{name} {age}", ["name"], "Template contains unsupported variable: 'age'"),
        ("{count:d}", ["count"], "forgot to provide a type"),
        ("{foo}", ["foo.bar"], "Invalid allowed field name"),
        ("{\u0660}", ["\u0660"], "Invalid allowed field name"),
        ("{\u0660}", [], "Positional fields are not supported"),
        ("{unclosed", ["unclosed"], "Invalid template"),
        ("{name!x}", ["name"], "Unknown conversion specifier"),
        ("{count!r:d}", [("count", int)], "Invalid template"),
        ("{a}", [("a", cast(Any, Any))], "Invalid type for allowed field"),
        ("{x}", [("x", cast(Any, "not_a_type"))], "Invalid type for allowed field"),
        ("{a}", [cast(Any, ("a", int, str))], "Invalid allowed field entry"),
        ("{a}", [cast(Any, ("a",))], "Invalid allowed field entry"),
        ("{name.__class__.__mro__}", ["name", "width"], "Attribute and index access"),
        ("{name[0]}", ["name", "width"], "Attribute and index access"),
        ("{name:{width.__class__}}", ["name", "width"], "Attribute and index access"),
        ("{}", ["name", "width"], "Positional fields"),
        ("{0}", ["name", "width"], "Positional fields"),
        # Python's Formatter supports at most one nested replacement level inside format_spec.
        ("{x:{width:{precision}}}", ["x", "width", "precision"], "Max string recursion exceeded"),
        # Provably invalid dynamic format specs.
        ("{x:{width}d}", [("x", str), ("width", int)], "Invalid template"),
        ("{x:{a}{b}d}", [("x", str), ("a", str), ("b", str)], "Invalid template"),
        ("{x:*{a}{s}8d}", [("x", str), ("a", str), ("s", str)], "Invalid template"),
        ("{x:???{kind}}", [("x", int), ("kind", str)], "Invalid template"),
        ("{x:???{a}{b}}", [("x", int), ("a", str), ("b", str)], "Invalid template"),
        ("{x:{w!r}}", [("x", int), ("w", str)], "Invalid template"),
        ("{x:{a!r}{b}}", [("x", int), ("a", str), ("b", str)], "Invalid template"),
        ("{x:{d}}", [("x", int), ("d", date)], "Invalid template"),
        ("{x:{a}{b}{d}}", [("x", int), ("a", str), ("b", str), ("d", date)], "Invalid template"),
        ("{x:.{prec}}", [("x", int), ("prec", int)], "Invalid template"),
    ],
)
def test_string_template_rejects_invalid_templates(
    template: str, fields: list[Any], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        StringTemplate(template, fields)


# Fields default to (name, type(value)) from kwargs; list names in `untyped` to omit types.
@pytest.mark.parametrize(
    ("template", "kwargs", "expected", "untyped"),
    [
        # Dynamic width, precision, align, sign, fill, group, and presentation-type tokens.
        ("{x:{width}.{prec}f}", dict(x=3.14159, width=8, prec=2), "    3.14", ()),
        ("{x:{width}}", dict(x="hi", width=5), "hi   ", ("x",)),
        ("{x:{sign}#x}", dict(x=255, sign="+"), "+0xff", ()),
        ("{x:*{align}10}", dict(x="hi", align="^"), "****hi****", ("x", "align")),
        ("{x:{fill}{align}#10x}", dict(x=15, fill="0", align=">"), "00000000xf", ()),
        ("{x:.2{kind}}", dict(x=42, kind="f"), "42.00", ()),
        ("{x:#{base}}", dict(x=42, base="x"), "0x2a", ()),
        ("{x:{width}.{prec}{kind}}", dict(x=42, width=8, prec=2, kind="f"), "   42.00", ()),
        ("{x:*{a}{w}.{p}{k}}", dict(x=7, a=">", w=6, p=1, k="f"), "***7.0", ()),
        ("{x:.{prec}}", dict(x=42, prec="2f"), "42.00", ()),
        ("{x:0{width}{kind}}", dict(x=42, width=5, kind="d"), "00042", ()),
        ("{x:.2{kind}}", dict(x="hello", kind="s"), "he", ("x",)),
        ("{dt:{fmt}}", dict(dt=_SAMPLE_DT, fmt="%Y-%m-%d"), "2026-05-01", ()),
        ("{x:*{align}{sign}8{kind}}", dict(x=42, align=">", sign="+", kind="d"), "*****+42", ()),
        ("{x:{f}{a}{s}#8{k}}", dict(x=42, f="*", a=">", s="+", k="x"), "***+0x2a", ()),
        ("{x:*{a}{w}{g}.{p}{k}}", dict(x=1234.5, a=">", w=10, g=",", p=2, k="f"), "**1,234.50", ()),
        # Candidate rules: dot-fill align, typed-field prefix advance, and align with digit peer.
        ("{n:.{align}10}", dict(n=5, align=">"), ".........5", ()),
        ("{n:{a}{w}{align}+8}", dict(n=5, a="", w=0, align=">"), "000000+5", ()),
        ("{x:*{align}{tens}0}", dict(x=Decimal(5), align=">", tens="1"), "*********5", ()),
    ],
)
def test_string_template_dynamic_formats(
    template: str, kwargs: dict[str, Any], expected: str, untyped: tuple[str, ...]
) -> None:
    fields: list[str | tuple[str, type]] = [
        k if k in untyped else (k, type(v)) for k, v in kwargs.items()
    ]
    assert StringTemplate(template, fields).format(**kwargs) == expected


def test_string_template_frozen_strict_and_serialization() -> None:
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
    unpickled = _pickle_round_trip(typed)
    assert unpickled == typed and unpickled.format(count=7) == "  7"

    # Real protocol-4 pickle written by PyPI strif==3.1.0 (list allowed_fields, no cache attr).
    v310 = pickle.loads(
        base64.b64decode(
            "gASVcAAAAAAAAACMFXN0cmlmLnN0cmluZ190ZW1wbGF0ZZSMDlN0cmluZ1RlbXBsYXRllJOUKYGUfZQojAh0"
            "ZW1wbGF0ZZSMCUhpIHtuYW1lfZSMDmFsbG93ZWRfZmllbGRzlF2UjARuYW1llGGMBnN0cmljdJSJdWIu"
        )
    )
    expected_v310 = StringTemplate("Hi {name}", ("name",))
    assert v310 == expected_v310 and v310.allowed_fields == ("name",)
    assert hash(v310) == hash(expected_v310) and v310.format(name="Ada") == "Hi Ada"

    # Malicious dict and slotted tuple states are rejected during __setstate__ re-validation.
    bad_dict = {"template": "{name.__class__}", "allowed_fields": ["name"], "strict": False}
    bad_tuple = (
        {"template": "{name[0]}", "allowed_fields": ["name"], "strict": False},
        {"tag": "v2"},
    )
    for cls, state in ((StringTemplate, bad_dict), (_SlottedTemplate, bad_tuple)):
        with pytest.raises(ValueError):
            cls.__new__(cls).__setstate__(cast(Any, state))


@pytest.mark.parametrize("clone", [copy.copy, copy.deepcopy, _pickle_round_trip])
@pytest.mark.parametrize(
    ("original", "expected"),
    [
        (_PrefixedTemplate("{msg}", ["msg"]), "[app] hi"),
        (_WithInitVarTemplate("{msg}", ["msg"], False, "[app] "), "[app] hi"),
        (_SlottedTemplate("Hi {msg}", ["msg"], tag="v2"), "Hi hi"),
    ],
    ids=["post_init_override", "init_var", "slotted"],
)
def test_string_template_subclass_copy_and_pickle(
    clone: Any, original: StringTemplate, expected: str
) -> None:
    restored = clone(original)
    assert type(restored) is type(original)
    assert restored == original and restored.format(msg="hi") == expected
    if isinstance(original, _SlottedTemplate):
        assert isinstance(restored, _SlottedTemplate) and restored.tag == original.tag


@pytest.mark.parametrize(
    ("template", "fields", "match"),
    [
        ("{x:" + "9" * 26 + "}", ["x"], "Too many decimal digits in format string"),
        ("{x:." + "9" * 26 + "f}", [("x", float)], "Too many decimal digits in format string"),
        ("{x:" + str(sys.maxsize + 1) + "}", ["x"], "Too many decimal digits in format string"),
        ("{x:9>" + "9" * 26 + "}", ["x"], "Too many decimal digits in format string"),
        ("{x:{w}" + "9" * 26 + "}", ["x", ("w", int)], "Too many decimal digits in format string"),
        ("{x:{w:" + "9" * 26 + "}}", ["x", ("w", int)], "Too many decimal digits in format string"),
        ("{x:.2147483648f}", [("x", float)], "Invalid template"),
        ("{x:.2147483648f}", [("x", int)], "Invalid template"),
        ("{x:.2147483648f}", [("x", bool)], "Invalid template"),
        ("{x:.1000000000000000000f}", [("x", Decimal)], "Invalid template"),
        ("{x:1000000000000000000f}", [("x", Decimal)], "Invalid template"),
    ],
)
def test_string_template_digit_limit_overflow_rejected(
    template: str, fields: list[Any], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        StringTemplate(template, fields)


def test_string_template_bounded_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_specs: list[str] = []
    real_format = format

    def spy_format(value: Any, format_spec: str = "") -> str:
        seen_specs.append(format_spec)
        return real_format(value, format_spec)

    # Implementation-level check: spy on module-level format() lookup to assert bounded specs
    # are passed during validation without allocating huge strings.
    monkeypatch.setattr(string_template_mod, "format", spy_format, raising=False)

    # Repeated nested widths and huge static widths/precisions stay O(1) at construction.
    for valid_tpl, valid_fields in (
        ("{x:" + "{w}" * 10 + "}", ["x", ("w", int)]),
        ("{x:999999999}", ["x"]),
        ("{x:999999999.999999999f}", [("x", float)]),
        ("{x:.999999999f}", [("x", Decimal)]),
        ("{x:0999999999}", ["x"]),
        ("{x:0>999999999}", ["x"]),
        ("{x:9^999999999}", ["x"]),
        ("{x:{w:999999999}}", ["x", ("w", int)]),
        ("{x:{w:.999999999f}}", ["x", ("w", float)]),
        ("{x:{w!s:999999999}}", ["x", ("w", int)]),
        ("{w!s:999999999}", [("w", datetime)]),
    ):
        StringTemplate(valid_tpl, valid_fields)

    # Leading zeros and exact sys.maxsize values stay valid and bounded.
    assert StringTemplate("{x:" + "0" * 30 + "}", ["x"]).format(x="a") == "a"
    assert StringTemplate("{x:." + str(sys.maxsize) + "s}", ["x"]).format(x="a") == "a"

    # Invalid specs with huge widths still raise ValueError without passing huge widths.
    for bad_tpl, bad_fields in (
        ("{x:0=999999999}", ["x"]),
        ("{x:999999999d}", ["x"]),
        ("{x:<0999999999}", [("x", Decimal)]),
        ("{x:10<999999999}", ["x"]),
        ("{x:{w!s:999999999}}", ["x", ("w", datetime)]),
    ):
        with pytest.raises(ValueError, match="Invalid template"):
            StringTemplate(bad_tpl, bad_fields)

    assert seen_specs
    assert all(int(d) < 1_000_000 for spec in seen_specs for d in re.findall(r"\d+", spec))
    assert {"01", "0>1", "<01", "0=1", "1.1f"} <= set(seen_specs)

    # Error messages quote the original spec and field name, not clamped or synthetic candidates.
    for bad_tpl, bad_fields, expected_quote, forbidden_quote in (
        ("{x:10<999}", ["x"], "'10<999'", "'11<1'"),
        ("{x:.{a}>8}", ["x", "a"], "'.{a}>8'", "'.>>1'"),
    ):
        with pytest.raises(ValueError, match="Invalid template") as exc_info:
            StringTemplate(bad_tpl, bad_fields)
        msg = str(exc_info.value)
        assert expected_quote in msg and "'x'" in msg and forbidden_quote not in msg

    # Python 3.11-3.13 Decimal rejects redundant leading zeros; Python 3.14+ accepts them.
    # Clamping preserves leading zeros verbatim so StringTemplate agrees with native format().
    for raw_spec, expected_clamped in (("0010", "001"), ("00.2f", "00.1f"), ("#.00", "#.00")):
        seen_specs.clear()
        try:
            native = real_format(Decimal(1), raw_spec)
        except ValueError:
            with pytest.raises(ValueError, match="Invalid template"):
                StringTemplate(f"{{x:{raw_spec}}}", [("x", Decimal)])
        else:
            tpl = StringTemplate(f"{{x:{raw_spec}}}", [("x", Decimal)])
            assert tpl.format(x=Decimal(1)) == native
        assert expected_clamped in seen_specs

    # Datetime strftime specs with literal digits (including long runs) are left untouched.
    seen_specs.clear()
    dt_tpl = StringTemplate("{dt:%Y-%m-%d 2026}", [("dt", datetime)])
    assert "%Y-%m-%d 2026" in seen_specs
    assert dt_tpl.format(dt=_SAMPLE_DT) == "2026-05-01 2026"
    dt_long = StringTemplate("{dt:%Y" + "9" * 30 + "}", [("dt", datetime)])
    assert dt_long.format(dt=_SAMPLE_DT) == "2026" + "9" * 30


def test_string_template_validation_work_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    # Implementation-level check: verify Formatter.convert_field scales linearly per field
    # and module-level format() calls stay within the probe budget for 200-field templates.
    formatter = string_template_mod._FORMATTER  # pyright: ignore[reportPrivateUsage]
    real_convert = formatter.convert_field
    convert_counts: list[int] = []

    def counting_convert(value: Any, conversion: str | None) -> Any:
        convert_counts[-1] += 1
        return real_convert(value, conversion)

    with monkeypatch.context() as mp:
        mp.setattr(formatter, "convert_field", counting_convert)
        for n in (32, 64):
            names = [f"field{i}" for i in range(n)]
            fmt = "{x:" + "".join(f"{{{name}!s}}" for name in names) + "d}"
            convert_counts.append(0)
            t = StringTemplate(fmt, [("x", int), *names])
            assert t.format(x=42, **dict.fromkeys(names, "")) == "42"
    assert convert_counts[1] <= 3 * convert_counts[0], convert_counts

    # Valid 6-field template needing an align probe after formatted fields stays within budget.
    t6 = StringTemplate("{n:*{a:.0}{b:.0}{c:.0}{d:.0}{e!s}{s!s}8}", [("n", int), *"abcdes"])
    assert t6.format(n=5, a="x", b="x", c="x", d="x", e=">", s="") == "*******5"

    calls = 0
    real_format = format

    def counting_format(value: object, spec: str = "") -> str:
        nonlocal calls
        calls += 1
        return real_format(value, spec)

    monkeypatch.setattr(string_template_mod, "format", counting_format, raising=False)
    names = [f"a{i}" for i in range(200)]
    for nested in ("{%s:1}", "{%s!s}"):
        for suffix in ("", "?"):
            calls = 0
            tpl = "{x:" + "".join(nested % name for name in names) + suffix + "}"
            if suffix:
                with pytest.raises(ValueError, match="Invalid template"):
                    StringTemplate(tpl, ["x", *names])
            else:
                StringTemplate(tpl, ["x", *names])
            assert calls < 20_000
