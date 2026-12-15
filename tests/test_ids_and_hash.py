import hashlib
import os
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

import strif
from strif import (
    DEV_NULL,
    Hash,
    __version__,
    base36_encode,
    clean_alphanum,
    clean_alphanum_hash,
    file_mtime_hash,
    format_iso_timestamp,
    hash_file,
    hash_string,
    iso_timestamp,
    new_timestamped_uid,
    new_uid,
)
from strif import strif as strif_mod

_BASE36 = re.compile(r"^[0-9a-z]+$")


def test_public_exports_and_version():
    assert isinstance(__version__, str) and len(__version__) > 0
    for name in strif.__all__:
        assert hasattr(strif, name)
    assert DEV_NULL.writable()


def test_iso_timestamps():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z", iso_timestamp())
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", iso_timestamp(microseconds=False))

    dt = datetime(2026, 5, 1, 14, 30, 5, 123456, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert format_iso_timestamp(dt) == "2026-05-01T09:00:05.123456Z"
    assert format_iso_timestamp(dt, microseconds=False) == "2026-05-01T09:00:05Z"


def test_new_uid_and_timestamped_uid(monkeypatch: pytest.MonkeyPatch):
    for bits in (1, 32, 64, 128):
        uid = new_uid(bits)
        assert _BASE36.fullmatch(uid)
        assert 36 ** len(uid) >= 2**bits
    assert new_uid() != new_uid()

    with pytest.raises(ValueError):
        new_uid(0)
    with pytest.raises(ValueError):
        new_uid(-8)

    t_uid = new_timestamped_uid()
    assert re.fullmatch(r"\d{8}T\d{6}Z-\d{6}-[0-9a-z]+", t_uid)
    assert new_timestamped_uid() != new_timestamped_uid()

    # Zero-microsecond boundary must still include Z- and 6-digit microseconds.
    class ZeroMicrosecondDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # pyright: ignore[reportMissingParameterType, reportUnknownParameterType]
            return datetime(2026, 12, 14, 8, 5, 9, 0, tzinfo=tz or UTC)

    monkeypatch.setattr(strif_mod, "datetime", ZeroMicrosecondDatetime)
    assert re.fullmatch(r"20261214T080509Z-000000-[0-9a-z]+", new_timestamped_uid(bits=32))


def test_base36_and_clean_alphanum():
    assert base36_encode(0) == "0"
    assert base36_encode(35) == "z"
    assert base36_encode(36) == "10"
    with pytest.raises(ValueError):
        base36_encode(-1)

    assert clean_alphanum("Hello, World! 123") == "Hello_World_123"
    assert clean_alphanum("Hello, World!", max_length=5) == "Hello"
    with pytest.raises(ValueError):
        clean_alphanum("abc", max_length=-1)

    assert clean_alphanum_hash("foo") == "foo_1e6gpc3ehk0mu2jqu8cg42g009s796b"
    assert len(clean_alphanum_hash("a" * 100, max_length=64)) == 64
    assert clean_alphanum_hash("foo", max_length=8) == hash_string("foo", "sha1").base36
    assert clean_alphanum_hash("") == hash_string("", "sha1").base36
    assert clean_alphanum_hash("foo", max_length=64, max_hash_len=8) == "foo_1e6gpc3e"
    with pytest.raises(ValueError):
        clean_alphanum_hash("foo", max_hash_len=0)
    with pytest.raises(ValueError):
        clean_alphanum_hash("foo", max_length=-1)


def test_hash_string_and_file(tmp_path: Path):
    h_foo = hash_string("foo")
    assert isinstance(h_foo, Hash)
    assert h_foo.algorithm == "sha1"
    assert h_foo.hex == "0beec7b5ea3f0fdbc95d0dd47f3c5bc275da8a33"
    assert h_foo.base64 == "C+7Hteo/D9vJXQ3UfzxbwnXaijM="
    assert h_foo.base36 == "1e6gpc3ehk0mu2jqu8cg42g009s796b"
    assert h_foo.with_prefix == "sha1:0beec7b5ea3f0fdbc95d0dd47f3c5bc275da8a33"
    # Algorithm names normalize so mixed-case spellings compare equal.
    assert hash_string("foo", "SHA256") == hash_string("foo", "sha256")

    # Binary payload larger than typical read buffers verifies streaming hash_file().
    payload = bytes(range(256)) * 500
    blob = tmp_path / "blob.bin"
    blob.write_bytes(payload)
    file_hash = hash_file(blob, "SHA256")
    assert file_hash.algorithm == "sha256"
    assert file_hash.hex == hashlib.sha256(payload).hexdigest()

    with pytest.raises(ValueError):
        hash_file(blob, "not-a-real-algo")


def test_file_mtime_hash(tmp_path: Path):
    f = tmp_path / ("very_long_filename_" + "x" * 60 + ".txt")
    f.write_text("abc")
    h1 = file_mtime_hash(f)
    assert len(h1) <= 64
    assert file_mtime_hash(f) == h1

    # Changing mtime or size changes the hash.
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    h2 = file_mtime_hash(f)
    assert h2 != h1
    f.write_text("abcdef")
    assert file_mtime_hash(f) != h2
