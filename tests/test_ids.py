import re
from datetime import UTC, datetime

import pytest

from strif import (
    base36_encode,
    clean_alphanum_hash,
    new_timestamped_uid,
    new_uid,
)
from strif import strif as strif_mod

_BASE36 = re.compile(r"^[0-9a-z]+$")


def test_new_uid_charset_and_length():
    assert _BASE36.match(new_uid())
    for bits in (1, 32, 64, 128):
        uid = new_uid(bits)
        assert _BASE36.match(uid)
        assert 36 ** len(uid) >= 2**bits
    with pytest.raises(ValueError):
        new_uid(0)
    with pytest.raises(ValueError):
        new_uid(-8)


def test_new_uid_is_random():
    assert new_uid() != new_uid()


def test_new_timestamped_uid_format(monkeypatch: pytest.MonkeyPatch):
    uid = new_timestamped_uid()
    assert re.fullmatch(r"\d{8}T\d{6}Z-\d{6}-[0-9a-z]+", uid)
    assert new_timestamped_uid() != new_timestamped_uid()

    # Zero-microsecond boundary must still include Z- and 6-digit microseconds.
    class ZeroMicrosecondDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # pyright: ignore[reportMissingParameterType, reportUnknownParameterType]
            return datetime(2026, 12, 14, 8, 5, 9, 0, tzinfo=tz or UTC)

    monkeypatch.setattr(strif_mod, "datetime", ZeroMicrosecondDatetime)
    zero_uid = new_timestamped_uid(bits=32)
    assert re.fullmatch(r"20261214T080509Z-000000-[0-9a-z]+", zero_uid)


def test_clean_alphanum_hash_and_base36_bounds():
    hashed = clean_alphanum_hash("a" * 100, max_length=64)
    assert len(hashed) == 64
    assert len(clean_alphanum_hash("foo", max_length=64, max_hash_len=8).rsplit("_", 1)[1]) == 8
    assert base36_encode(0) == "0"
    assert base36_encode(36) == "10"
    with pytest.raises(ValueError):
        base36_encode(-1)
    with pytest.raises(ValueError):
        clean_alphanum_hash("foo", max_hash_len=0)
