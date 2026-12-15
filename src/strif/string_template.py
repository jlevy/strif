import decimal
import functools
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from string import Formatter
from typing import Any

__all__ = ["StringTemplate"]

_FORMATTER = Formatter()
_VALID_CONVERSIONS = (None, "s", "r", "a")
_UNSENT = object()
_STANDARD_FORMAT_TYPES = (str, int, float, bool, Decimal)
_ALIGN_CHARS = ("<", ">", "=", "^")
_ALIGN_PREFIX_RE = re.compile(r"^(.?[<>=^])", re.DOTALL)
_DIGIT_RUN_RE = re.compile(r"\d+")
_NON_TRAILING_STR_CANDIDATES = ("", ">", "1")
_TRAILING_STR_CANDIDATES = ("", "s", "f", "d", "x", ">", "1")
_TRAILING_AFTER_DOT_STR_CANDIDATES = ("1", "1f")
_INT_MAX = 2**31 - 1
_MAX_DYNAMIC_PROBE_CHARS = 20_000


def _digit_run_exceeds_limit(digits: str, limit: int) -> bool:
    """Return True if a decimal digit run exceeds `limit` (including Unicode digits)."""
    value = 0
    for ch in digits.lstrip("0"):
        d = int(ch)
        if value > (limit - d) // 10:
            return True
        value = value * 10 + d
    return False


def _check_literal_digit_overflow(spec: str, sample: Any) -> None:
    """
    Reject literal widths or precisions exceeding Python's native formatting limits
    before clamping bounds them for O(1) validation.
    """
    if not spec or not isinstance(sample, _STANDARD_FORMAT_TYPES):
        return

    prefix_match = _ALIGN_PREFIX_RE.match(spec)
    rest = spec[len(prefix_match.group(1)) :] if prefix_match else spec
    is_decimal = isinstance(sample, Decimal)
    is_numeric = isinstance(sample, (int, float))
    for match in _DIGIT_RUN_RE.finditer(rest):
        digits = match.group(0)
        if _digit_run_exceeds_limit(digits, sys.maxsize):
            raise ValueError("Too many decimal digits in format string")
        if is_decimal and _digit_run_exceeds_limit(digits, decimal.MAX_PREC):
            raise ValueError("format specification exceeds internal limits of _decimal")
        if (
            is_numeric
            and match.start() > 0
            and rest[match.start() - 1] == "."
            and _digit_run_exceeds_limit(digits, _INT_MAX)
        ):
            raise ValueError("precision too big")


def _bound_format_spec_for_validation(spec: str, sample: Any) -> str:
    """
    Clamp numeric widths and precisions in standard format specs so validation stays O(1)
    regardless of rendered output size, while preserving format-flag validity.
    """
    if not spec or not isinstance(sample, _STANDARD_FORMAT_TYPES):
        return spec

    prefix_match = _ALIGN_PREFIX_RE.match(spec)
    prefix = prefix_match.group(1) if prefix_match else ""
    rest = spec[len(prefix) :]

    def clamp(match: re.Match[str]) -> str:
        digits = match.group(0)
        if (
            not prefix
            and match.start() == 0
            and rest[match.end() : match.end() + 1] in _ALIGN_CHARS
        ):
            return "11"
        significant = digits.lstrip("0")
        return digits[: len(digits) - len(significant)] + ("1" if significant else "")

    return prefix + _DIGIT_RUN_RE.sub(clamp, rest)


def _sample_value_for_type(expected_type: type | None, *, for_format_spec: bool = False) -> Any:
    """
    Return a safe sample value for validating a format specification,
    or `_UNSENT` if the type cannot be sampled without invoking unknown constructors.
    """
    if expected_type is None or expected_type is str:
        return "1" if for_format_spec else "sample"
    if expected_type is bool:
        return True if for_format_spec else False
    if expected_type is int:
        return 1 if for_format_spec else 0
    if expected_type is float:
        return 1.0 if for_format_spec else 0.0
    if expected_type is Decimal:
        return Decimal(1) if for_format_spec else Decimal(0)
    if expected_type is datetime:
        return datetime(2000, 1, 1)
    if expected_type is date:
        return date(2000, 1, 1)
    if expected_type is time:
        return time(0, 0)
    return _UNSENT


def _is_valid_field_name(name: str) -> bool:
    return (
        bool(name)
        and not name.isdecimal()
        and "." not in name
        and "[" not in name
        and "]" not in name
    )


def _is_valid_field_type(expected_type: Any) -> bool:
    if not isinstance(expected_type, type):
        return False
    try:
        isinstance(_UNSENT, expected_type)
    except TypeError:
        return False
    return True


def _build_field_types_uncached(
    allowed_fields: tuple[str | tuple[str, type | None], ...],
) -> dict[str, type | None]:
    return {
        entry[0] if isinstance(entry, tuple) else entry: (
            entry[1] if isinstance(entry, tuple) else None
        )
        for entry in allowed_fields
    }


_build_field_types = functools.lru_cache(maxsize=256)(_build_field_types_uncached)


@dataclass(frozen=True)
class StringTemplate:
    """
    A validated template string that supports only specified plain field names
    (no positional fields and no attribute or item traversal).
    Can subclass to have a type with a given set of `allowed_fields`.

    Untyped fields are validated as `str`; pass `(name, type)` in `allowed_fields` to
    validate non-string format specs (e.g., `d`, `f`). Dynamic format tokens (nested
    replacement fields inside a format spec) are validated by sampling representative
    values, assuming each nested field supplies a single token. Unpickling and copying
    re-validate the restored template state.

    Examples:
    >>> t = StringTemplate("{name} is {age} years old", ["name", "age"])
    >>> t.format(name="Alice", age=30)
    'Alice is 30 years old'

    >>> t = StringTemplate("{count:3d}@{price:.2f}", [("count", int), ("price", float)])
    >>> t.format(count=10, price=19.99)
    ' 10@19.99'
    """

    template: str

    allowed_fields: Sequence[str | tuple[str, type | None]]
    """Allowed field names. For non-string format specs like `d` or `f`, pass `(name, type)`."""
    # Sequence is covariant so compatible with list[str].

    strict: bool = False
    """If True, raise a `ValueError` in `format()` when unexpected keyword arguments are passed."""

    def _validate(self) -> None:
        if not isinstance(self.template, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValueError("Template must be a string")

        # Freeze allowed_fields so the frozen dataclass is genuinely immutable and hashable.
        frozen_fields = tuple(self.allowed_fields)
        object.__setattr__(self, "allowed_fields", frozen_fields)

        field_types: dict[str, type | None] = {}
        for entry in frozen_fields:
            if isinstance(entry, tuple):
                if len(entry) != 2:
                    raise ValueError(
                        f"Invalid allowed field entry: expected (name, type) pair, got {entry!r}"
                    )
                field_name, expected_type = entry
            else:
                field_name, expected_type = entry, None
            if not isinstance(field_name, str) or not _is_valid_field_name(field_name):  # pyright: ignore[reportUnnecessaryIsInstance]
                raise ValueError(f"Invalid allowed field name: {field_name!r}")
            if expected_type is not None and not _is_valid_field_type(expected_type):
                raise ValueError(
                    f"Invalid type for allowed field '{field_name}': expected a type, got {expected_type!r}"
                )
            field_types[field_name] = expected_type

        self._validate_template_fragment(self.template, field_types)

    def __post_init__(self) -> None:
        self._validate()

    def __setstate__(
        self,
        state: dict[str, Any] | tuple[dict[str, Any] | None, dict[str, Any] | None],
    ) -> None:
        if isinstance(state, tuple):
            inst_dict, slot_state = state
            for mapping in (inst_dict, slot_state):
                if mapping:
                    for key, value in mapping.items():
                        object.__setattr__(self, key, value)
        else:
            for key, value in state.items():
                object.__setattr__(self, key, value)
        self._validate()

    @classmethod
    def _expand_sample_format_specs(
        cls, format_spec: str, field_types: dict[str, type | None]
    ) -> Iterator[str] | None:
        """
        Lazily yield representative concrete format-spec candidates by substituting sample
        values for nested fields in `format_spec`, or return `None` if any nested field has
        an unsamplable custom type.

        Rules:
        - Base candidates substitute each non-trailing str/untyped field with `""`, `">"`, or
          `"1"` (keeping `"1"` directly after `"."` for precision), and the trailing
          str/untyped field (if any) with representative presentation/align/width tokens.
        - Additional align-probe candidates assign `">"` to one eligible non-trailing
          str/untyped field that can land at index 0 or 1 (after an optional fill character,
          accounting for repr/ascii quotes and non-str typed fields) while trying `""` and
          `"1"` for other non-trailing str/untyped fields.
        - Base candidates are always yielded first (at most O(1) candidates); align probes
          stop once rendered/scanned probe characters exceed `_MAX_DYNAMIC_PROBE_CHARS` so
          both accepted and rejected templates stay O(n) in template length.
        """
        parsed_spec = list(_FORMATTER.parse(format_spec))
        nested_fields: dict[str, tuple[type | None, bool]] = {}
        trailing_str_field: str | None = None
        if parsed_spec:
            last_field = parsed_spec[-1][1]
            if last_field is not None:
                last_type = field_types[last_field]
                if last_type is None or last_type is str:
                    trailing_str_field = last_field

        for literal, nested_field, _nested_spec, _nested_conv in parsed_spec:
            if nested_field is None:
                continue
            expected = field_types[nested_field]
            if _sample_value_for_type(expected, for_format_spec=True) is _UNSENT:
                return None
            after_dot = literal.endswith(".")
            prev = nested_fields.get(nested_field)
            nested_fields[nested_field] = (expected, after_dot or (prev[1] if prev else False))

        non_trailing_str_count = sum(
            1
            for name, (expected, after_dot) in nested_fields.items()
            if (expected is None or expected is str)
            and not after_dot
            and name != trailing_str_field
        )
        # Identify non-trailing str/untyped fields that can land at index 0 or 1 of the
        # rendered spec to supply an align token (e.g. `*{align}{sign}8{kind}`).
        # Deduplicate plain fields per (min_prefix_len, after_dot) slot so candidate
        # generation stays bounded even with many adjacent fields.
        align_fields_at_1: list[str] = []
        align_fields_at_0: list[str] = []
        seen_align_slots: set[tuple[int, bool]] = set()
        seen_align_names: set[str] = set()
        min_prefix_len = 0
        for literal, nested_field, nested_spec, nested_conv in parsed_spec:
            min_prefix_len += len(literal)
            if nested_field is None:
                continue
            expected = field_types[nested_field]
            is_str_like = expected is None or expected is str
            if (
                min_prefix_len <= 1
                and is_str_like
                and nested_field != trailing_str_field
                and nested_field not in seen_align_names
            ):
                after_dot = literal.endswith(".")
                is_plain = not nested_spec and nested_conv is None
                slot = (min_prefix_len, after_dot)
                if not is_plain or slot not in seen_align_slots:
                    if is_plain:
                        seen_align_slots.add(slot)
                    seen_align_names.add(nested_field)
                    if min_prefix_len == 1:
                        align_fields_at_1.append(nested_field)
                    else:
                        align_fields_at_0.append(nested_field)
            if nested_conv in ("r", "a"):
                min_prefix_len += 2
            elif not is_str_like:
                min_prefix_len += 1

        align_fields = align_fields_at_1 + align_fields_at_0

        # String/untyped nested fields can supply align, sign, fill, width, or (at the
        # trailing position) presentation-type tokens, so try representative candidates
        # (keeping "1" directly after "." for precision).
        str_defaults = _NON_TRAILING_STR_CANDIDATES if non_trailing_str_count > 0 else ("1",)
        if trailing_str_field is not None:
            trailing_after_dot = nested_fields[trailing_str_field][1]
            trailing_defaults: tuple[str | None, ...] = (
                _TRAILING_AFTER_DOT_STR_CANDIDATES
                if trailing_after_dot
                else _TRAILING_STR_CANDIDATES
            )
        else:
            trailing_defaults = (None,)

        def build_candidate(
            str_default: str,
            trailing_default: str | None,
            align_field: str | None = None,
        ) -> str:
            sample_values: dict[str, Any] = {}
            for nested_field, (expected, after_dot) in nested_fields.items():
                if nested_field == align_field:
                    sample_values[nested_field] = ">"
                elif nested_field == trailing_str_field and trailing_default is not None:
                    sample_values[nested_field] = trailing_default
                elif expected is None or expected is str:
                    sample_values[nested_field] = "1" if after_dot else str_default
                else:
                    sample_values[nested_field] = _sample_value_for_type(
                        expected, for_format_spec=True
                    )
            parts: list[str] = []
            for literal, nested_field, nested_spec, nested_conv in parsed_spec:
                parts.append(literal)
                if nested_field is None:
                    continue
                val = sample_values[nested_field]
                if nested_conv is not None:
                    val = _FORMATTER.convert_field(val, nested_conv)
                if nested_spec:
                    bounded_nested = _bound_format_spec_for_validation(nested_spec, val)
                    parts.append(format(val, bounded_nested))
                else:
                    parts.append(format(val, ""))
            return "".join(parts)

        spec_len = len(format_spec)

        def iter_candidates() -> Iterator[str]:
            seen_candidates: set[str] = set()
            for str_default in str_defaults:
                for trailing_default in trailing_defaults:
                    candidate = build_candidate(str_default, trailing_default)
                    if candidate not in seen_candidates:
                        seen_candidates.add(candidate)
                        yield candidate

            probe_chars = 0
            for align_field in align_fields:
                if non_trailing_str_count >= 2 or nested_fields[align_field][1]:
                    for other_default in ("", "1"):
                        for trailing_default in trailing_defaults:
                            if probe_chars + spec_len > _MAX_DYNAMIC_PROBE_CHARS:
                                return
                            candidate = build_candidate(
                                other_default, trailing_default, align_field
                            )
                            probe_chars += max(len(candidate), spec_len)
                            if candidate not in seen_candidates:
                                seen_candidates.add(candidate)
                                yield candidate

        return iter_candidates()

    @classmethod
    def _validate_template_fragment(
        cls,
        fragment: str,
        field_types: dict[str, type | None],
        _depth: int = 0,
    ) -> None:
        if _depth > 1:
            raise ValueError("Invalid template: Max string recursion exceeded")
        try:
            parsed = list(_FORMATTER.parse(fragment))
        except ValueError as e:
            raise ValueError(f"Invalid template: {e}") from None

        for _literal, field_name, format_spec, conversion in parsed:
            if field_name is None:
                continue
            if field_name == "" or field_name.isdecimal():
                raise ValueError(f"Positional fields are not supported in template: {field_name!r}")
            if "." in field_name or "[" in field_name or "]" in field_name:
                raise ValueError(
                    f"Attribute and index access are not supported in template: {field_name!r}"
                )
            if field_name not in field_types:
                raise ValueError(f"Template contains unsupported variable: {field_name!r}")
            if conversion not in _VALID_CONVERSIONS:
                raise ValueError(f"Unknown conversion specifier: {conversion!r}")

            if format_spec:
                has_nested = "{" in format_spec or "}" in format_spec
                if has_nested:
                    cls._validate_template_fragment(format_spec, field_types, _depth + 1)

                # Conversion specifiers (!r, !s, !a) convert the value to str before
                # format_spec is applied.
                sample = (
                    "sample"
                    if conversion is not None
                    else _sample_value_for_type(field_types[field_name])
                )
                if sample is not _UNSENT:
                    try:
                        if has_nested:
                            for literal, _nf, _ns, _nc in _FORMATTER.parse(format_spec):
                                _check_literal_digit_overflow(literal, sample)
                        else:
                            _check_literal_digit_overflow(format_spec, sample)
                        candidates: Iterator[str] | None = (
                            cls._expand_sample_format_specs(format_spec, field_types)
                            if has_nested
                            else iter((format_spec,))
                        )
                    except (ValueError, TypeError) as e:
                        raise ValueError(
                            "Invalid template (forgot to provide a type when using "
                            f"non-str format strings?): invalid format spec {format_spec!r} "
                            f"for field {field_name!r}: {e}"
                        ) from None
                    if candidates is not None:
                        last_err: Exception | None = None
                        last_bounded: str | None = None
                        try:
                            for candidate in candidates:
                                bounded = _bound_format_spec_for_validation(candidate, sample)
                                try:
                                    format(sample, bounded)
                                    last_err = None
                                    break
                                except (ValueError, TypeError) as e:
                                    last_err = e
                                    last_bounded = bounded
                        except (ValueError, TypeError) as e:
                            raise ValueError(
                                "Invalid template (forgot to provide a type when using "
                                f"non-str format strings?): invalid format spec {format_spec!r} "
                                f"for field {field_name!r}: {e}"
                            ) from None
                        if last_err is not None:
                            if not has_nested and last_bounded == format_spec:
                                raise ValueError(
                                    "Invalid template (forgot to provide a type when using "
                                    f"non-str format strings?): invalid format spec {format_spec!r} "
                                    f"for field {field_name!r}: {last_err}"
                                ) from None
                            raise ValueError(
                                "Invalid template (forgot to provide a type when using "
                                f"non-str format strings?): invalid format spec {format_spec!r} "
                                f"for field {field_name!r} (for object of type "
                                f"{type(sample).__name__!r})"
                            ) from None

    def format(self, **kwargs: Any) -> str:
        allowed = (
            self.allowed_fields
            if isinstance(self.allowed_fields, tuple)
            else tuple(self.allowed_fields)
        )
        try:
            field_types = _build_field_types(allowed)
        except TypeError:
            field_types = _build_field_types_uncached(allowed)
        if self.strict:
            unexpected_keys = sorted(kwargs.keys() - field_types.keys())
            if unexpected_keys:
                raise ValueError(f"Unexpected keyword arguments: {', '.join(unexpected_keys)}")

        for name, expected_type in field_types.items():
            if name in kwargs and expected_type is not None:
                val = kwargs[name]
                # Reject bool when int is expected since bool subclasses int in Python.
                is_bool_for_int = expected_type is int and isinstance(val, bool)
                if is_bool_for_int or not isinstance(val, expected_type):
                    raise ValueError(
                        f"Invalid type for '{name}': expected {expected_type.__name__} "
                        f"but got {val!r} ({type(val).__name__})"
                    )

        return self.template.format(**kwargs)

    def __bool__(self) -> bool:
        return bool(self.template)
