from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from string import Formatter
from typing import Any

__all__ = ["StringTemplate"]

_FORMATTER = Formatter()
_VALID_CONVERSIONS = (None, "s", "r", "a")
_UNSENT = object()


def _sample_value_for_type(expected_type: type | None) -> Any:
    """
    Return a safe sample value for validating a static format specification,
    or `_UNSENT` if the type cannot be sampled without invoking unknown constructors.
    """
    if expected_type is None or expected_type is str:
        return "sample"
    if expected_type is bool:
        return False
    if expected_type is int:
        return 0
    if expected_type is float:
        return 0.0
    if expected_type is Decimal:
        return Decimal(0)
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
        and not name.isdigit()
        and "." not in name
        and "[" not in name
        and "]" not in name
    )


@dataclass(frozen=True)
class StringTemplate:
    """
    A validated template string that supports only specified plain field names
    (no positional fields and no attribute or item traversal).
    Can subclass to have a type with a given set of `allowed_fields`.
    Provide a type with a field name to validate non-string format specs (e.g., `d`, `f`).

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

    _field_types_cache: dict[str, type | None] = field(
        init=False, repr=False, compare=False, hash=False
    )

    def __post_init__(self) -> None:
        if not isinstance(self.template, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValueError("Template must be a string")

        # Freeze allowed_fields so the frozen dataclass is genuinely immutable and hashable.
        frozen_fields = tuple(self.allowed_fields)
        object.__setattr__(self, "allowed_fields", frozen_fields)

        field_types: dict[str, type | None] = {}
        for entry in frozen_fields:
            if isinstance(entry, tuple):
                field_name, expected_type = entry
            else:
                field_name, expected_type = entry, None
            if not isinstance(field_name, str) or not _is_valid_field_name(field_name):  # pyright: ignore[reportUnnecessaryIsInstance]
                raise ValueError(f"Invalid allowed field name: {field_name!r}")
            if expected_type is not None and not isinstance(expected_type, type):  # pyright: ignore[reportUnnecessaryIsInstance]
                raise ValueError(
                    f"Invalid type for allowed field '{field_name}': expected a type, got {expected_type!r}"
                )
            field_types[field_name] = expected_type

        object.__setattr__(self, "_field_types_cache", field_types)
        self._validate_template_fragment(self.template, field_types)

    @classmethod
    def _validate_template_fragment(
        cls, fragment: str, field_types: dict[str, type | None]
    ) -> None:
        try:
            parsed = list(_FORMATTER.parse(fragment))
        except ValueError as e:
            raise ValueError(f"Invalid template: {e}") from None

        for _literal, field_name, format_spec, conversion in parsed:
            if field_name is None:
                continue
            if field_name == "" or field_name.isdigit():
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
                if "{" in format_spec or "}" in format_spec:
                    cls._validate_template_fragment(format_spec, field_types)
                else:
                    # Conversion specifiers (!r, !s, !a) convert the value to str before
                    # format_spec is applied.
                    sample = (
                        "sample"
                        if conversion is not None
                        else _sample_value_for_type(field_types[field_name])
                    )
                    if sample is not _UNSENT:
                        try:
                            format(sample, format_spec)
                        except (ValueError, TypeError) as e:
                            raise ValueError(
                                "Invalid template (forgot to provide a type when using "
                                f"non-str format strings?): {e}"
                            ) from None

    def _field_types(self) -> dict[str, type | None]:
        return self._field_types_cache

    def format(self, **kwargs: Any) -> str:
        field_types = self._field_types_cache
        unexpected_keys = sorted(set(kwargs.keys()) - field_types.keys())
        if self.strict and unexpected_keys:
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
