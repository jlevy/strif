import errno
import os
import stat
import subprocess
from pathlib import Path

import pytest

from strif import (
    atomic_output_file,
    atomic_write_bytes,
    atomic_write_text,
    chmod_native,
    copy_to_backup,
    copyfile_atomic,
    copytree_atomic,
    file_mtime_hash,
    is_truthy,
    move_file,
    move_to_backup,
    rmtree_or_file,
    temp_output_dir,
    temp_output_file,
)


def test_atomic_output_file_happy_path(tmp_path: Path):
    out = tmp_path / "out.txt"
    with atomic_output_file(out) as tmp:
        tmp.write_text("hello")
    assert out.read_text() == "hello"
    assert not list(tmp_path.glob("*.partial"))


def test_atomic_output_file_leaves_partial_on_exception(tmp_path: Path):
    out = tmp_path / "out.txt"
    with pytest.raises(RuntimeError):
        with atomic_output_file(out) as tmp:
            tmp.write_text("partial")
            raise RuntimeError("boom")
    assert not out.exists()
    assert list(tmp_path.glob("*.partial"))


def test_atomic_output_file_with_backup_suffix(tmp_path: Path):
    out = tmp_path / "out.txt"
    out.write_text("old")
    with atomic_output_file(out, backup_suffix=".bak") as tmp:
        tmp.write_text("new")
    assert out.read_text() == "new"
    assert (tmp_path / "out.txt.bak").read_text() == "old"


def test_atomic_output_file_make_parents(tmp_path: Path):
    target = tmp_path / "sub" / "nested" / "out.txt"
    with atomic_output_file(target, make_parents=True) as tmp:
        tmp.write_text("deep")
    assert target.read_text() == "deep"


def test_atomic_output_file_raises_if_target_is_dir(tmp_path: Path):
    target = tmp_path / "target"
    target.mkdir()
    with pytest.raises(FileExistsError):
        with atomic_output_file(target) as tmp:
            tmp.write_text("x")


def test_atomic_output_file_force_replaces_dir(tmp_path: Path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "child.txt").write_text("child")
    with atomic_output_file(target, force=True) as tmp:
        tmp.write_text("now a file")
    assert target.is_file()
    assert target.read_text() == "now a file"


def test_atomic_output_file_timestamp_backups_do_not_clobber(tmp_path: Path):
    out = tmp_path / "out.txt"
    out.write_text("v1")
    with atomic_output_file(out, backup_suffix="{timestamp}.bak") as tmp:
        tmp.write_text("v2")
    with atomic_output_file(out, backup_suffix="{timestamp}.bak") as tmp:
        tmp.write_text("v3")
    # Each write keeps its own uniquely-named backup, so both prior versions survive.
    backups = sorted(p.read_text() for p in tmp_path.glob("out.txt*bak"))
    assert out.read_text() == "v3"
    assert backups == ["v1", "v2"]


def test_atomic_write_text_and_bytes(tmp_path: Path):
    text_path = tmp_path / "a.txt"
    atomic_write_text(text_path, "hello")
    assert text_path.read_text() == "hello"

    bytes_path = tmp_path / "b.bin"
    atomic_write_bytes(bytes_path, b"\x00\x01\x02")
    assert bytes_path.read_bytes() == b"\x00\x01\x02"


def test_atomic_write_text_make_parents_and_backup(tmp_path: Path):
    nested = tmp_path / "sub" / "a.txt"
    atomic_write_text(nested, "first", make_parents=True)
    atomic_write_text(nested, "second", backup_suffix=".bak")
    assert nested.read_text() == "second"
    assert (tmp_path / "sub" / "a.txt.bak").read_text() == "first"


@pytest.mark.skipif(not os.path.exists("/proc/self/fd"), reason="Linux-only fd accounting")
def test_temp_output_file_no_fd_leak():
    before = len(os.listdir("/proc/self/fd"))
    for _ in range(5):
        with temp_output_file() as (_fd, _path):
            pass
    after = len(os.listdir("/proc/self/fd"))
    assert after == before


def test_temp_output_file_user_close_still_works():
    with temp_output_file() as (fd, _path):
        os.close(fd)  # Double-close in cleanup must be swallowed.


def test_temp_output_dir_cleanup():
    with temp_output_dir() as d:
        (d / "a.txt").write_text("x")
    assert not d.exists()


def test_is_truthy_bool_inputs():
    assert is_truthy(True) is True
    assert is_truthy(False) is False


def test_is_truthy_string_inputs():
    for val in ("true", "yes", "1", "on", "y", "True", "  YES  "):
        assert is_truthy(val) is True, f"Expected True for {val!r}"
    for val in ("false", "no", "0", "off", "n", ""):
        assert is_truthy(val) is False, f"Expected False for {val!r}"


def test_is_truthy_numeric():
    assert is_truthy(0) is False
    assert is_truthy(1) is True
    assert is_truthy(0.0) is False
    assert is_truthy(3.14) is True


def test_is_truthy_sized():
    assert is_truthy([]) is False
    assert is_truthy([1]) is True
    assert is_truthy({}) is False
    assert is_truthy({"a": 1}) is True


def test_is_truthy_strict():
    with pytest.raises(ValueError):
        is_truthy(object(), strict=True)
    assert is_truthy(object(), strict=False) is True


def test_copy_to_backup_silent_if_missing(tmp_path: Path):
    copy_to_backup(tmp_path / "nonexistent.txt")


def test_copy_to_backup_copies(tmp_path: Path):
    src = tmp_path / "file.txt"
    src.write_text("data")
    copy_to_backup(src, backup_suffix=".bak")
    assert src.read_text() == "data"
    assert (tmp_path / "file.txt.bak").read_text() == "data"


def test_move_file_with_backup(tmp_path: Path):
    src = tmp_path / "src.txt"
    dest = tmp_path / "dest.txt"
    dest.write_text("old")
    src.write_text("new")
    move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    assert dest.read_text() == "new"
    assert not src.exists()
    assert (tmp_path / "dest.txt.bak").read_text() == "old"


def test_move_file_creates_parents(tmp_path: Path):
    src = tmp_path / "src.txt"
    src.write_text("content")
    dest = tmp_path / "sub" / "dest.txt"
    move_file(src, dest, keep_backup=False)
    assert dest.read_text() == "content"


def test_atomic_output_file_preserves_existing_dest_and_handles_edge_cases(tmp_path: Path):
    existing = tmp_path / "existing.txt"
    existing.write_text("original")
    with pytest.raises(RuntimeError):
        with atomic_output_file(existing) as tmp:
            tmp.write_text("corrupt")
            raise RuntimeError("boom")
    assert existing.read_text() == "original"

    # Writing a directory over an existing file requires force=True and cleans up .partial on error.
    file_target = tmp_path / "as_file"
    file_target.write_text("file")
    with pytest.raises(FileExistsError):
        with atomic_output_file(file_target, force=False) as tmp:
            tmp.mkdir()
            (tmp / "inner.txt").write_text("x")
    assert file_target.read_text() == "file"
    assert not list(tmp_path.glob("as_file*.partial"))

    with atomic_output_file(file_target, force=True) as tmp:
        tmp.mkdir()
        (tmp / "inner.txt").write_text("replaced")
    assert file_target.is_dir()
    assert (file_target / "inner.txt").read_text() == "replaced"

    with pytest.raises(ValueError):
        with atomic_output_file(tmp_path / ".."):
            pass

    if os.name == "posix":
        # Replacing a symlink-to-directory replaces the link without touching its target dir.
        real_dir = tmp_path / "real_dir"
        real_dir.mkdir()
        (real_dir / "keep.txt").write_text("safe")
        link_to_dir = tmp_path / "link_to_dir"
        link_to_dir.symlink_to(real_dir)
        atomic_write_text(link_to_dir, "regular file")
        assert link_to_dir.is_file() and not link_to_dir.is_symlink()
        assert (real_dir / "keep.txt").read_text() == "safe"

        # Atomic publication of a dangling symlink succeeds via lexists().
        dangling_dest = tmp_path / "dangling_dest"
        with atomic_output_file(dangling_dest) as tmp:
            tmp.symlink_to("nonexistent_target")
        assert dangling_dest.is_symlink()
        assert os.readlink(dangling_dest) == "nonexistent_target"


def test_atomic_write_mode_and_devnull(tmp_path: Path):
    atomic_write_text(os.devnull, "discarded")
    atomic_write_bytes(os.devnull, b"discarded")

    if os.name == "posix":
        secret = tmp_path / "secret.txt"
        atomic_write_text(secret, "top-secret", mode=0o600)
        assert stat.S_IMODE(secret.stat().st_mode) == 0o600
        blob = tmp_path / "secret.bin"
        atomic_write_bytes(blob, b"\x01\x02", mode=0o600)
        assert stat.S_IMODE(blob.stat().st_mode) == 0o600


def test_backup_contracts_and_failure_preservation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    src = tmp_path / "data.txt"
    src.write_text("v1")
    assert move_to_backup(src, backup_suffix=None) is None
    assert copy_to_backup(src, backup_suffix=None) is None
    assert src.exists()

    with pytest.raises(ValueError):
        move_to_backup(tmp_path / "does_not_exist.txt", backup_suffix="/bad")
    with pytest.raises(ValueError):
        with atomic_output_file(tmp_path / "new.txt", backup_suffix="/bad"):
            pass

    bak = copy_to_backup(src, backup_suffix=".bak")
    assert bak is not None
    assert bak == tmp_path / "data.txt.bak"
    assert bak.read_text() == "v1"

    # A failed copy_to_backup must leave any existing backup intact.
    def fail_copy(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("simulated copy failure")

    monkeypatch.setattr("strif.strif.shutil.copyfile", fail_copy)
    with pytest.raises(PermissionError):
        copy_to_backup(src, backup_suffix=".bak")
    assert bak.read_text() == "v1"

    # Backing up a directory over an existing regular-file .bak replaces it cleanly.
    src_dir = tmp_path / "mydir"
    src_dir.mkdir()
    (src_dir / "a.txt").write_text("inside")
    old_file_bak = tmp_path / "mydir.bak"
    old_file_bak.write_text("stale file")
    moved = move_to_backup(src_dir, backup_suffix=".bak")
    assert moved == old_file_bak
    assert (old_file_bak / "a.txt").read_text() == "inside"


def test_move_file_safety_and_exdev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dest = tmp_path / "important.txt"
    dest.write_text("precious")
    with pytest.raises(FileNotFoundError):
        move_file(tmp_path / "missing.txt", dest, keep_backup=True)
    assert dest.read_text() == "precious"
    assert not list(tmp_path.glob("important.txt*.bak"))

    # Moving a file onto itself is a safe no-op.
    move_file(str(dest), str(dest), keep_backup=True)
    assert dest.read_text() == "precious"
    assert not list(tmp_path.glob("important.txt*.bak"))

    # Case-only rename works on both case-insensitive (macOS/Windows) and case-sensitive FS.
    case_src = tmp_path / "case_name.txt"
    case_dst = tmp_path / "CASE_NAME.txt"
    case_src.write_text("cased")
    move_file(case_src, case_dst, keep_backup=True)
    assert case_dst.read_text() == "cased"
    assert not list(tmp_path.glob("CASE_NAME.txt*.bak"))
    assert "CASE_NAME.txt" in {p.name for p in tmp_path.iterdir()}

    # keep_backup=False refuses to overwrite an existing destination.
    src = tmp_path / "src.txt"
    src.write_text("new")
    with pytest.raises(FileExistsError):
        move_file(src, dest, keep_backup=False)
    assert dest.read_text() == "precious"

    # Simulated cross-device move (EXDEV) stages atomically then removes source.
    real_replace = os.replace

    def raise_exdev_for_src(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dest:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    monkeypatch.setattr("strif.strif.os.replace", raise_exdev_for_src)
    move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    assert dest.read_text() == "new"
    assert not src.exists()
    assert (tmp_path / "important.txt.bak").read_text() == "precious"


def test_temp_output_file_closes_fd_on_exception():
    leaked_fd: int | None = None
    kept_path: Path | None = None
    with pytest.raises(RuntimeError):
        with temp_output_file(always_clean=False) as (fd, path):
            leaked_fd = fd
            kept_path = path
            raise RuntimeError("boom")
    assert leaked_fd is not None and kept_path is not None
    with pytest.raises(OSError):
        os.fstat(leaked_fd)
    assert kept_path.exists()
    rmtree_or_file(kept_path)

    with pytest.raises(RuntimeError):
        with temp_output_file(always_clean=True) as (fd2, path2):
            leaked_fd = fd2
            kept_path = path2
            raise RuntimeError("boom")
    with pytest.raises(OSError):
        os.fstat(leaked_fd)
    assert not kept_path.exists()


def test_copyfile_and_copytree_metadata_and_force(tmp_path: Path):
    src = tmp_path / "script.sh"
    src.write_text("#!/bin/sh\necho hi\n")
    if os.name == "posix":
        os.chmod(src, 0o755)
    target_ns = 1_700_000_000_123_456_789
    os.utime(src, ns=(target_ns, target_ns))

    dst = tmp_path / "script_copy.sh"
    copyfile_atomic(src, dst)
    copyfile_atomic(src, os.devnull)
    assert dst.stat().st_mtime_ns == src.stat().st_mtime_ns
    assert file_mtime_hash(src).split("_")[-1] != ""
    if os.name == "posix":
        assert stat.S_IMODE(dst.stat().st_mode) == 0o755

    src_dir = tmp_path / "tree_src"
    src_dir.mkdir()
    (src_dir / "f.txt").write_text("v2")
    dst_dir = tmp_path / "tree_dst"
    dst_dir.mkdir()
    (dst_dir / "old.txt").write_text("v1")
    copytree_atomic(src_dir, dst_dir, force=True)
    assert (dst_dir / "f.txt").read_text() == "v2"
    assert not (dst_dir / "old.txt").exists()

    if os.name == "posix":
        link_src = tmp_path / "link_src"
        link_src.symlink_to("missing_target")
        link_dst = tmp_path / "link_dst"
        copytree_atomic(link_src, link_dst, symlinks=True)
        assert link_dst.is_symlink()
        assert os.readlink(link_dst) == "missing_target"


def test_rmtree_or_file_broken_symlink_and_ignore_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    if os.name == "posix":
        broken = tmp_path / "broken_link"
        broken.symlink_to(tmp_path / "does_not_exist")
        assert os.path.lexists(broken)
        rmtree_or_file(broken, ignore_errors=True)
        assert not os.path.lexists(broken)

    f = tmp_path / "locked.txt"
    f.write_text("x")

    def fail_unlink(_p: object) -> None:
        raise PermissionError("cannot unlink")

    monkeypatch.setattr("strif.strif.os.unlink", fail_unlink)
    rmtree_or_file(f, ignore_errors=True)
    with pytest.raises(PermissionError):
        rmtree_or_file(f, ignore_errors=False)


def test_chmod_native_option_guard_and_platform(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if os.name == "posix":
        dash_file = tmp_path / "-leading-dash.txt"
        dash_file.write_text("hi")
        os.chmod(dash_file, 0o755)
        chmod_native(dash_file, "-x")
        # Bare "-x" respects process umask, so owner-execute is always cleared.
        assert stat.S_IMODE(dash_file.stat().st_mode) & 0o100 == 0
        chmod_native(dash_file, "a-x")
        assert stat.S_IMODE(dash_file.stat().st_mode) == 0o644
        with pytest.raises(subprocess.CalledProcessError):
            chmod_native(dash_file, "-N")

    monkeypatch.setattr("strif.strif.os.name", "nt")
    with pytest.raises(NotImplementedError):
        chmod_native(tmp_path / "any.txt", "+x")
