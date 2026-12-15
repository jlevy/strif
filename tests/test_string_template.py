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
        self,
        template: str,
        allowed_fields: list[str],
        strict: bool = False,
        tag: str = "v1",
    ) -> None:
        object.__setattr__(self, "tag", tag)
        super().__init__(template, allowed_fields, strict)


def _pickle_round_trip(obj: StringTemplate) -> StringTemplate:
    return cast(StringTemplate, pickle.loads(pickle.dumps(obj)))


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
    with pytest.raises(ValueError, match="Invalid type for allowed field"):
        StringTemplate("{a}", [("a", cast(Any, Any))])
    with pytest.raises(ValueError, match="Invalid allowed field entry"):
        StringTemplate("{a}", [cast(Any, ("a", int, str))])
    with pytest.raises(ValueError, match="Invalid allowed field entry"):
        StringTemplate("{a}", [cast(Any, ("a",))])

    # Non-decimal Unicode digits like superscript '²' are valid keyword names in str.format.
    sup = StringTemplate("{²}", ["²"])
    assert sup.format(**{"²": "ok"}) == "ok"
    # Decimal Unicode digits (e.g. Arabic-Indic zero) remain positional and are rejected.
    with pytest.raises(ValueError, match="Invalid allowed field name"):
        StringTemplate("{\u0660}", ["\u0660"])
    with pytest.raises(ValueError, match="Positional fields are not supported"):
        StringTemplate("{\u0660}", [])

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

    # Real protocol-4 pickle written by PyPI strif==3.1.0 (list allowed_fields, no cache attr).
    v310_blob = base64.b64decode(
        "gASVcAAAAAAAAACMFXN0cmlmLnN0cmluZ190ZW1wbGF0ZZSMDlN0cmluZ1RlbXBsYXRllJOUKYGUfZQojAh0"
        "ZW1wbGF0ZZSMCUhpIHtuYW1lfZSMDmFsbG93ZWRfZmllbGRzlF2UjARuYW1llGGMBnN0cmljdJSJdWIu"
    )
    v310 = pickle.loads(v310_blob)
    assert v310 == StringTemplate("Hi {name}", ["name"])
    assert v310.allowed_fields == ("name",)
    assert hash(v310) == hash(StringTemplate("Hi {name}", ("name",)))
    assert v310.format(name="Ada") == "Hi Ada"
    with pytest.raises(ValueError):
        bad_state = StringTemplate.__new__(StringTemplate)
        bad_state.__setstate__(
            {"template": "{name.__class__}", "allowed_fields": ["name"], "strict": False}
        )

    # Slotted subclass tuple state (inst_dict, slot_state) round-trips and validates.
    slotted = _SlottedTemplate("Hi {name}", ["name"], tag="v2")
    for clone in (copy.copy, copy.deepcopy, _pickle_round_trip):
        restored_slotted = clone(slotted)
        assert isinstance(restored_slotted, _SlottedTemplate)
        assert restored_slotted == slotted
        assert restored_slotted.tag == "v2"
        assert restored_slotted.format(name="Ada") == "Hi Ada"
    with pytest.raises(ValueError):
        bad_slotted = _SlottedTemplate.__new__(_SlottedTemplate)
        bad_slotted.__setstate__(
            (
                {"template": "{name[0]}", "allowed_fields": ["name"], "strict": False},
                {"tag": "v2"},
            )
        )

    # Conversion specifiers (!r/!s/!a) produce str before format_spec runs.
    conv_tpl = StringTemplate("{count!r:10s}", [("count", int)])
    assert conv_tpl.format(count=42) == "42        "
    with pytest.raises(ValueError, match="Invalid template"):
        StringTemplate("{count!r:d}", [("count", int)])
    with pytest.raises(ValueError, match="Invalid type for allowed field"):
        StringTemplate("{x}", [("x", cast(Any, "not_a_type"))])


def test_string_template_bounded_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_specs: list[tuple[Any, str]] = []
    real_format = format

    def spy_format(value: Any, format_spec: str = "") -> str:
        seen_specs.append((value, format_spec))
        return real_format(value, format_spec)

    # Implementation-level check: spy on module-level format() lookup to assert bounded specs
    # are passed during validation without allocating huge strings.
    monkeypatch.setattr(string_template_mod, "format", spy_format, raising=False)

    # Repeated nested widths and huge static widths/precisions stay O(1) at construction.
    StringTemplate("{x:" + "{w}" * 10 + "}", ["x", ("w", int)])
    StringTemplate("{x:999999999}", ["x"])
    StringTemplate("{x:999999999.999999999f}", [("x", float)])
    StringTemplate("{x:.999999999f}", [("x", Decimal)])
    StringTemplate("{x:0999999999}", ["x"])
    StringTemplate("{x:0>999999999}", ["x"])
    StringTemplate("{x:9^999999999}", ["x"])
    StringTemplate("{x:{w:999999999}}", ["x", ("w", int)])
    StringTemplate("{x:{w:.999999999f}}", ["x", ("w", float)])
    StringTemplate("{x:{w!s:999999999}}", ["x", ("w", int)])
    StringTemplate("{w!s:999999999}", [("w", datetime)])

    # Invalid specs with huge widths still raise ValueError without passing huge widths.
    for bad_template, bad_fields in (
        ("{x:0=999999999}", ["x"]),
        ("{x:999999999d}", ["x"]),
        ("{x:<0999999999}", [("x", Decimal)]),
        ("{x:10<999999999}", ["x"]),
        ("{x:{w!s:999999999}}", ["x", ("w", datetime)]),
    ):
        with pytest.raises(ValueError, match="Invalid template"):
            StringTemplate(bad_template, bad_fields)

    # Literal widths/precisions exceeding sys.maxsize fail before clamping, while
    # leading zeros and exact sys.maxsize values stay valid and bounded.
    assert StringTemplate("{x:" + "0" * 30 + "}", ["x"]).format(x="a") == "a"
    assert StringTemplate("{x:." + str(sys.maxsize) + "s}", ["x"]).format(x="a") == "a"
    for overflow_template, overflow_fields in (
        ("{x:" + "9" * 26 + "}", ["x"]),
        ("{x:." + "9" * 26 + "f}", [("x", float)]),
        ("{x:" + str(sys.maxsize + 1) + "}", ["x"]),
        ("{x:9>" + "9" * 26 + "}", ["x"]),
        ("{x:{w}" + "9" * 26 + "}", ["x", ("w", int)]),
        ("{x:{w:" + "9" * 26 + "}}", ["x", ("w", int)]),
    ):
        with pytest.raises(ValueError, match="Too many decimal digits in format string"):
            StringTemplate(overflow_template, overflow_fields)

    assert seen_specs
    for _value, spec in seen_specs:
        for digits in re.findall(r"\d+", spec):
            assert int(digits) < 1_000_000, f"unbounded format spec passed to format(): {spec!r}"

    # Verify zero-pad flag and fill+align prefix preservation in bounded specs.
    specs_only = [spec for _value, spec in seen_specs]
    assert "01" in specs_only
    assert "0>1" in specs_only
    assert "<01" in specs_only
    assert "0=1" in specs_only
    assert "1.1f" in specs_only

    # Verify error messages quote the original spec and field name, not clamped or synthetic specs.
    with pytest.raises(ValueError, match="Invalid template") as exc_info:
        StringTemplate("{x:10<999}", ["x"])
    assert "'10<999'" in str(exc_info.value)
    assert "'x'" in str(exc_info.value)
    assert "'11<1'" not in str(exc_info.value)

    with pytest.raises(ValueError, match="Invalid template") as dyn_exc_info:
        StringTemplate("{x:.{a}>8}", ["x", "a"])
    assert "'.{a}>8'" in str(dyn_exc_info.value)
    assert "'x'" in str(dyn_exc_info.value)
    assert "'.>>1'" not in str(dyn_exc_info.value)

    # Verify leading zeros are preserved verbatim during clamping (e.g. Decimal 0010 -> 001).
    seen_specs.clear()
    for raw_spec, expected_clamped in (
        ("0010", "001"),
        ("00.2f", "00.1f"),
        ("#.00", "#.00"),
    ):
        try:
            StringTemplate(f"{{x:{raw_spec}}}", [("x", Decimal)])
        except ValueError:
            pass
        assert any(spec == expected_clamped for _value, spec in seen_specs), (
            f"expected clamped spec {expected_clamped!r} for {raw_spec!r}, saw {seen_specs!r}"
        )

    # Datetime strftime specs with literal digits (including long runs) are left untouched.
    seen_specs.clear()
    dt_tpl = StringTemplate("{dt:%Y-%m-%d 2026}", [("dt", datetime)])
    assert any(spec == "%Y-%m-%d 2026" for _value, spec in seen_specs)
    assert dt_tpl.format(dt=datetime(2026, 5, 1)) == "2026-05-01 2026"
    dt_long = StringTemplate("{dt:%Y" + "9" * 30 + "}", [("dt", datetime)])
    assert dt_long.format(dt=datetime(2026, 5, 1)) == "2026" + "9" * 30


def test_string_template_dynamic_presentation_types() -> None:
    dyn_prec_kind = StringTemplate("{x:.2{kind}}", [("x", int), ("kind", str)])
    assert dyn_prec_kind.format(x=42, kind="f") == "42.00"

    dyn_base = StringTemplate("{x:#{base}}", [("x", int), ("base", str)])
    assert dyn_base.format(x=42, base="x") == "0x2a"

    dyn_full = StringTemplate(
        "{x:{width}.{prec}{kind}}", [("x", int), ("width", int), ("prec", int), ("kind", str)]
    )
    assert dyn_full.format(x=42, width=8, prec=2, kind="f") == "   42.00"

    dyn_align_kind = StringTemplate(
        "{x:*{align}{width}.{prec}{kind}}",
        [("x", int), ("align", str), ("width", int), ("prec", int), ("kind", str)],
    )
    assert dyn_align_kind.format(x=7, align=">", width=6, prec=1, kind="f") == "***7.0"

    dyn_after_dot = StringTemplate("{x:.{prec}}", [("x", int), ("prec", str)])
    assert dyn_after_dot.format(x=42, prec="2f") == "42.00"

    dyn_zero_kind = StringTemplate(
        "{x:0{width}{kind}}", [("x", int), ("width", int), ("kind", str)]
    )
    assert dyn_zero_kind.format(x=42, width=5, kind="d") == "00042"

    dyn_str_kind = StringTemplate("{x:.2{kind}}", ["x", ("kind", str)])
    assert dyn_str_kind.format(x="hello", kind="s") == "he"

    dyn_dt = StringTemplate("{dt:{fmt}}", [("dt", datetime), ("fmt", str)])
    assert dyn_dt.format(dt=datetime(2026, 5, 1), fmt="%Y-%m-%d") == "2026-05-01"

    # Independent dynamic format tokens (fill, align, sign, group, kind) validate cleanly.
    dyn_align_sign = StringTemplate(
        "{x:*{align}{sign}8{kind}}",
        [("x", int), ("align", str), ("sign", str), ("kind", str)],
    )
    assert dyn_align_sign.format(x=42, align=">", sign="+", kind="d") == "*****+42"

    dyn_fill_align_sign = StringTemplate(
        "{x:{fill}{align}{sign}#8{kind}}",
        [("x", int), ("fill", str), ("align", str), ("sign", str), ("kind", str)],
    )
    assert dyn_fill_align_sign.format(x=42, fill="*", align=">", sign="+", kind="x") == "***+0x2a"

    dyn_grouped = StringTemplate(
        "{x:*{align}{width}{group}.{prec}{kind}}",
        [
            ("x", float),
            ("align", str),
            ("width", int),
            ("group", str),
            ("prec", int),
            ("kind", str),
        ],
    )
    assert (
        dyn_grouped.format(x=1234.5, align=">", width=12, group=",", prec=2, kind="f")
        == "****1,234.50"
    )

    # Pin candidate rules: dot-fill align, typed-field prefix advance, and align with non-empty peer.
    dot_fill = StringTemplate("{n:.{align}10}", [("n", int), ("align", str)])
    assert dot_fill.format(n=5, align=">") == ".........5"

    typed_advance = StringTemplate(
        "{n:{a}{w}{align}+8}", [("n", int), ("a", str), ("w", int), ("align", str)]
    )
    assert typed_advance.format(n=5, a="", w=0, align=">") == "000000+5"

    align_with_digit_peer = StringTemplate(
        "{x:*{align}{tens}0}", [("x", Decimal), ("align", str), ("tens", str)]
    )
    assert align_with_digit_peer.format(x=Decimal(5), align=">", tens="1") == "*********5"

    # Valid template needing an align probe after several formatted fields stays within budget.
    multi_probe = StringTemplate(
        "{n:*{a:.0}{b:.0}{c:.0}{d:.0}{e!s}{s!s}8}",
        [("n", int), "a", "b", "c", "d", "e", "s"],
    )
    assert multi_probe.format(n=5, a="x", b="x", c="x", d="x", e=">", s="") == "*******5"

    # Provably invalid specs still fail at construction.
    for bad_template, bad_fields in (
        ("{x:{width}d}", [("x", str), ("width", int)]),
        ("{x:{a}{b}d}", [("x", str), ("a", str), ("b", str)]),
        ("{x:*{align}{sign}8d}", [("x", str), ("align", str), ("sign", str)]),
        ("{x:???{kind}}", [("x", int), ("kind", str)]),
        ("{x:???{a}{b}}", [("x", int), ("a", str), ("b", str)]),
        ("{x:{width:{precision}}}", ["x", "width", "precision"]),
        ("{x:{w!r}}", [("x", int), ("w", str)]),
        ("{x:{a!r}{b}}", [("x", int), ("a", str), ("b", str)]),
        ("{x:{d}}", [("x", int), ("d", date)]),
        ("{x:{a}{b}{d}}", [("x", int), ("a", str), ("b", str), ("d", date)]),
        ("{x:.{prec}}", [("x", int), ("prec", int)]),
    ):
        with pytest.raises(ValueError, match="Invalid template"):
            StringTemplate(bad_template, bad_fields)


@pytest.mark.parametrize("clone", [copy.copy, copy.deepcopy, _pickle_round_trip])
@pytest.mark.parametrize(
    "original",
    [
        _PrefixedTemplate("{msg}", ["msg"]),
        _WithInitVarTemplate("{msg}", ["msg"], False, "[app] "),
    ],
    ids=["post_init_override", "init_var"],
)
def test_string_template_subclass_copy_and_pickle(clone: Any, original: StringTemplate) -> None:
    restored = clone(original)
    assert restored == original
    assert restored.format(msg="hi") == "[app] hi"


@pytest.mark.parametrize(
    ("template", "fields"),
    [
        ("{x:.2147483648f}", [("x", float)]),
        ("{x:.2147483648f}", [("x", int)]),
        ("{x:.2147483648f}", [("x", bool)]),
        ("{x:.1000000000000000000f}", [("x", Decimal)]),
        ("{x:1000000000000000000f}", [("x", Decimal)]),
    ],
)
def test_string_template_native_digit_limit_overflow_rejected(
    template: str, fields: list[tuple[str, type]]
) -> None:
    with pytest.raises(ValueError, match="Invalid template"):
        StringTemplate(template, fields)


@pytest.mark.parametrize("spec", ["0010", "00.2f", "#.00"])
def test_string_template_decimal_leading_zeros_match_native_format(spec: str) -> None:
    # Python 3.11-3.13 Decimal rejects redundant leading zeros; Python 3.14+ accepts them.
    # Clamping must preserve leading zeros so StringTemplate agrees with native format().
    try:
        native_result = format(Decimal(1), spec)
    except ValueError:
        native_result = None

    if native_result is None:
        with pytest.raises(ValueError, match="Invalid template"):
            StringTemplate(f"{{x:{spec}}}", [("x", Decimal)])
    else:
        tpl = StringTemplate(f"{{x:{spec}}}", [("x", Decimal)])
        assert tpl.format(x=Decimal(1)) == native_result


def test_string_template_validation_work_bounded_per_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Implementation-level check: count Formatter.convert_field calls to verify validation
    # scales linearly rather than quadratically in the number of distinct converted fields.
    formatter = string_template_mod._FORMATTER  # pyright: ignore[reportPrivateUsage]
    convert = formatter.convert_field
    counts: list[int] = []

    def count(value: Any, conversion: str | None) -> Any:
        counts[-1] += 1
        return convert(value, conversion)

    monkeypatch.setattr(formatter, "convert_field", count)
    for n in (32, 64):
        names = [f"field{i}" for i in range(n)]
        fmt = "{x:" + "".join("{" + name + "!s}" for name in names) + "d}"
        counts.append(0)
        t = StringTemplate(fmt, [("x", int), *names])
        assert t.format(x=42, **dict.fromkeys(names, "")) == "42"
    assert counts[1] <= 3 * counts[0], counts


@pytest.mark.parametrize("suffix", ["", "?"], ids=["accepted", "rejected"])
@pytest.mark.parametrize("nested", ["{%s:1}", "{%s!s}"], ids=["spec", "conversion"])
def test_string_template_candidate_work_is_bounded(
    monkeypatch: pytest.MonkeyPatch, nested: str, suffix: str
) -> None:
    # Implementation-level check: count module-level format() calls across accepted and
    # rejected templates with many distinct nested fields to enforce the probe budget.
    calls = 0
    real_format = format

    def counting_format(value: object, spec: str = "") -> str:
        nonlocal calls
        calls += 1
        return real_format(value, spec)

    monkeypatch.setattr(string_template_mod, "format", counting_format, raising=False)
    names = [f"a{i}" for i in range(200)]
    template = "{x:" + "".join(nested % n for n in names) + suffix + "}"
    if suffix:
        with pytest.raises(ValueError, match="Invalid template"):
            StringTemplate(template, ["x", *names])
    else:
        StringTemplate(template, ["x", *names])
    assert calls < 20_000
