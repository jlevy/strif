from collections.abc import Iterable
from typing import NamedTuple

__all__ = ["Insertion", "insert_multiple", "Replacement", "replace_multiple"]


class Insertion(NamedTuple):
    offset: int
    text: str


def insert_multiple(text: str, insertions: Iterable[Insertion | tuple[int, str]]) -> str:
    """
    Insert multiple strings into `text` at the given offsets simultaneously.

    Negative offsets index from the end of `text`; out-of-bounds offsets clamp to `[0, len(text)]`.
    Multiple insertions at the same normalized offset preserve their input order.
    """
    text_len = len(text)
    normalized: list[tuple[int, str]] = []
    for offset, insertion in insertions:
        norm_offset = offset + text_len if offset < 0 else offset
        norm_offset = max(0, min(text_len, norm_offset))
        normalized.append((norm_offset, insertion))

    normalized.sort(key=lambda item: item[0])

    chunks: list[str] = []
    last_end = 0
    for offset, insertion in normalized:
        chunks.append(text[last_end:offset])
        chunks.append(insertion)
        last_end = offset
    chunks.append(text[last_end:])
    return "".join(chunks)


class Replacement(NamedTuple):
    start: int
    end: int
    text: str


def replace_multiple(text: str, replacements: Iterable[Replacement | tuple[int, int, str]]) -> str:
    """
    Replace multiple non-overlapping substrings in `text` simultaneously.

    Each replacement is `(start, end, new_text)` with `0 <= start <= end`.
    Raises `ValueError` on negative offsets, reversed ranges (`start > end`),
    or overlapping replacements.
    """
    validated: list[tuple[int, int, str]] = []
    for start, end, new_text in replacements:
        if start < 0 or end < 0:
            raise ValueError(f"Replacement offsets must be non-negative: ({start}, {end})")
        if start > end:
            raise ValueError(f"Replacement start ({start}) must not exceed end ({end})")
        validated.append((start, end, new_text))

    validated.sort(key=lambda item: (item[0], item[1]))

    chunks: list[str] = []
    last_end = 0
    for start, end, new_text in validated:
        if start < last_end:
            raise ValueError("Overlapping replacements are not allowed.")
        chunks.append(text[last_end:start])
        chunks.append(new_text)
        last_end = end
    chunks.append(text[last_end:])
    return "".join(chunks)
