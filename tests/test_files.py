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
    make_parent_dirs,
    move_file,
    move_to_backup,
    rmtree_or_file,
    temp_output_dir,
    temp_output_file,
)


def test_atomic_output_file_core_and_backups(tmp_path: Path):
    out = tmp_path / "sub" / "nested" / "out.txt"
    with atomic_output_file(out, make_parents=True) as tmp:
        tmp.write_text("v1")
    assert out.read_text() == "v1"
    assert not list(out.parent.glob("*.partial"))

    # Fixed and timestamped backups.
    with atomic_output_file(out, backup_suffix=".bak") as tmp:
        tmp.write_text("v2")
    assert out.read_text() == "v2"
    assert (out.parent / "out.txt.bak").read_text() == "v1"

    with atomic_output_file(out, backup_suffix="{timestamp}.bak") as tmp:
        tmp.write_text("v3")
    with atomic_output_file(out, backup_suffix="{timestamp}.bak") as tmp:
        tmp.write_text("v4")
    ts_backups = sorted(
        p.read_text() for p in out.parent.glob("out.txt*.bak") if p.name != "out.txt.bak"
    )
    assert out.read_text() == "v4"
    assert ts_backups == ["v2", "v3"]


def test_atomic_output_file_failure_injection_and_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Pre-commit exception leaves existing destination untouched and retains .partial for debugging.
    existing = tmp_path / "existing.txt"
    existing.write_text("original")
    pre_commit_tmp: Path | None = None
    with pytest.raises(RuntimeError):
        with atomic_output_file(existing) as tmp:
            pre_commit_tmp = tmp
            tmp.write_text("partial")
            raise RuntimeError("boom")
    assert existing.read_text() == "original"
    assert pre_commit_tmp is not None and pre_commit_tmp.exists()

    # Missing staged file raises OSError.
    with pytest.raises(OSError, match="target file missing"):
        with atomic_output_file(tmp_path / "never_written.txt"):
            pass

    # Failure during commit (Path.replace) preserves existing dest and cleans up the exact staged file.
    def fail_replace(_self: Path, _target: Path) -> Path:
        raise OSError(errno.EIO, "simulated commit failure")

    failed_tmp: Path | None = None
    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated commit failure"):
        with atomic_output_file(existing) as tmp:
            failed_tmp = tmp
            tmp.write_text("new content")
    monkeypatch.undo()
    assert existing.read_text() == "original"
    assert failed_tmp is not None and not failed_tmp.exists()

    # Invalid destination names and invalid backup_suffix are rejected before yielding.
    with pytest.raises(ValueError):
        with atomic_output_file(tmp_path / ".."):
            pass
    with pytest.raises(ValueError):
        with atomic_output_file(tmp_path / "fresh.txt", backup_suffix="/bad"):
            pass
    with pytest.raises(ValueError):
        with atomic_output_file(tmp_path / "fresh.txt", backup_suffix=""):
            pass


def test_atomic_output_file_dirs_and_symlinks(tmp_path: Path):
    dir_target = tmp_path / "dir_target"
    dir_target.mkdir()
    (dir_target / "child.txt").write_text("child")

    with pytest.raises(FileExistsError):
        with atomic_output_file(dir_target) as tmp:
            tmp.write_text("x")
    assert not list(tmp_path.glob("dir_target*.partial"))

    with atomic_output_file(dir_target, force=True) as tmp:
        tmp.write_text("now a file")
    assert dir_target.is_file() and dir_target.read_text() == "now a file"

    # Writing a directory over an existing file requires force=True.
    with pytest.raises(FileExistsError):
        with atomic_output_file(dir_target, force=False) as tmp:
            tmp.mkdir()
            (tmp / "inner.txt").write_text("x")
    assert dir_target.read_text() == "now a file"
    assert not list(tmp_path.glob("dir_target*.partial"))

    with atomic_output_file(dir_target, force=True) as tmp:
        tmp.mkdir()
        (tmp / "inner.txt").write_text("dir again")
    assert (dir_target / "inner.txt").read_text() == "dir again"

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


def test_atomic_write_text_bytes_mode_and_devnull(tmp_path: Path):
    nested = tmp_path / "sub" / "a.txt"
    atomic_write_text(nested, "café", make_parents=True, encoding="latin-1")
    assert nested.read_bytes() == "café".encode("latin-1")

    atomic_write_text(nested, "second", backup_suffix=".bak")
    assert nested.read_text() == "second"
    assert (tmp_path / "sub" / "a.txt.bak").read_bytes() == "café".encode("latin-1")

    bytes_path = tmp_path / "b.bin"
    atomic_write_bytes(bytes_path, b"\x00\x01\x02")
    assert bytes_path.read_bytes() == b"\x00\x01\x02"

    atomic_write_text(os.devnull, "discarded")
    atomic_write_bytes(os.devnull, b"discarded")

    # Exercise mode path across all platforms; assert exact POSIX mode bits on POSIX.
    secret_txt = tmp_path / "secret.txt"
    atomic_write_text(secret_txt, "top-secret", mode=0o600)
    assert secret_txt.read_text() == "top-secret"
    secret_bin = tmp_path / "secret.bin"
    atomic_write_bytes(secret_bin, b"\x01\x02", mode=0o600)
    assert secret_bin.read_bytes() == b"\x01\x02"
    if os.name == "posix":
        assert stat.S_IMODE(secret_txt.stat().st_mode) == 0o600
        assert stat.S_IMODE(secret_bin.stat().st_mode) == 0o600


def test_make_parent_dirs(tmp_path: Path):
    target = tmp_path / "a" / "b" / "file.txt"
    returned = make_parent_dirs(str(target))
    assert returned == target
    assert target.parent.is_dir()


def test_backup_helpers_and_failure_preservation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    assert move_to_backup(tmp_path / "missing.txt") is None
    assert copy_to_backup(tmp_path / "missing.txt") is None
    with pytest.raises(ValueError):
        move_to_backup(tmp_path / "missing.txt", backup_suffix="/bad")
    with pytest.raises(ValueError):
        copy_to_backup(tmp_path / "missing.txt", backup_suffix="/bad")

    src = tmp_path / "data.txt"
    src.write_text("v1")
    assert move_to_backup(src, backup_suffix=None) is None
    assert copy_to_backup(src, backup_suffix=None) is None

    bak = copy_to_backup(src, backup_suffix=".bak")
    assert bak == tmp_path / "data.txt.bak"
    assert bak is not None and bak.read_text() == "v1"

    # A failed copy_to_backup or move_to_backup must preserve any pre-existing file backup.
    def fail_copy(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("simulated copy failure")

    monkeypatch.setattr("strif.strif.shutil.copyfile", fail_copy)
    with pytest.raises(PermissionError):
        copy_to_backup(src, backup_suffix=".bak")
    monkeypatch.undo()
    assert bak.read_text() == "v1"

    def fail_replace(_self: Path, _target: Path) -> Path:
        raise PermissionError("simulated replace failure")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(PermissionError):
        move_to_backup(src, backup_suffix=".bak")
    monkeypatch.undo()
    assert bak.read_text() == "v1"

    # Directory backup works for both copy_to_backup and move_to_backup (even over a regular file).
    src_dir = tmp_path / "mydir"
    src_dir.mkdir()
    (src_dir / "a.txt").write_text("inside")
    dir_copy = copy_to_backup(src_dir, backup_suffix=".copy")
    assert dir_copy is not None and (dir_copy / "a.txt").read_text() == "inside"

    old_file_bak = tmp_path / "mydir.bak"
    old_file_bak.write_text("stale file")
    moved = move_to_backup(src_dir, backup_suffix=".bak")
    assert moved == old_file_bak
    assert (old_file_bak / "a.txt").read_text() == "inside"


def test_move_file_safety_parents_and_exdev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dest = tmp_path / "important.txt"
    dest.write_text("precious")
    with pytest.raises(FileNotFoundError):
        move_file(tmp_path / "missing.txt", dest, keep_backup=True)
    assert dest.read_text() == "precious"
    assert not list(tmp_path.glob("important.txt*.bak"))

    # Moving a path onto itself is a no-op (also exercises str arguments).
    move_file(str(dest), str(dest), keep_backup=True)
    assert dest.read_text() == "precious"

    # Case-only rename works cleanly on case-insensitive (macOS/Windows) and case-sensitive FS.
    case_src = tmp_path / "case_name.txt"
    case_dst = tmp_path / "CASE_NAME.txt"
    case_src.write_text("cased")
    move_file(case_src, case_dst, keep_backup=True)
    assert case_dst.read_text() == "cased"
    assert not list(tmp_path.glob("CASE_NAME.txt*.bak"))
    assert "CASE_NAME.txt" in {p.name for p in tmp_path.iterdir()}

    src = tmp_path / "src.txt"
    src.write_text("new")
    with pytest.raises(FileExistsError):
        move_file(src, dest, keep_backup=False)
    assert dest.read_text() == "precious"

    # Simulated cross-device move (EXDEV) stages atomically before removing source.
    real_replace = os.replace

    def raise_exdev_for_src(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dest:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    monkeypatch.setattr("strif.strif.os.replace", raise_exdev_for_src)
    move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()
    assert dest.read_text() == "new"
    assert not src.exists()
    assert (tmp_path / "important.txt.bak").read_text() == "precious"

    # Parent creation on fresh nested destination.
    nested_dest = tmp_path / "sub" / "moved.txt"
    move_file(dest, nested_dest, keep_backup=False)
    assert nested_dest.read_text() == "new"


def test_temp_output_file_and_dir_lifecycles(tmp_path: Path):
    work_root = tmp_path / "nested_tmp"

    # Normal exit closes fd (verified portably via os.fstat -> EBADF) and deletes file.
    with temp_output_file(dir=work_root, make_parents=True) as (fd, path):
        assert path.parent == work_root
        assert path.exists()
    with pytest.raises(OSError):
        os.fstat(fd)
    assert not path.exists()

    # Caller closing fd manually must not break cleanup.
    with temp_output_file() as (fd_manual, path_manual):
        os.close(fd_manual)
    assert not path_manual.exists()

    # Exception with always_clean=False closes fd but keeps file for debugging.
    fd_err: int | None = None
    path_err: Path | None = None
    with pytest.raises(RuntimeError):
        with temp_output_file(always_clean=False) as (fd_err, path_err):
            raise RuntimeError("boom")
    assert fd_err is not None and path_err is not None
    with pytest.raises(OSError):
        os.fstat(fd_err)
    assert path_err.exists()
    rmtree_or_file(path_err)

    # Exception with always_clean=True closes fd and removes file.
    fd_clean: int | None = None
    path_clean: Path | None = None
    with pytest.raises(RuntimeError):
        with temp_output_file(always_clean=True) as (fd_clean, path_clean):
            raise RuntimeError("boom")
    assert fd_clean is not None and path_clean is not None
    with pytest.raises(OSError):
        os.fstat(fd_clean)
    assert not path_clean.exists()

    # temp_output_dir normal exit, error retention, and always_clean=True.
    with temp_output_dir(dir=work_root, make_parents=True) as d:
        (d / "a.txt").write_text("x")
    assert not d.exists()

    d_keep: Path | None = None
    with pytest.raises(RuntimeError):
        with temp_output_dir(always_clean=False) as d_keep:
            raise RuntimeError("boom")
    assert d_keep is not None and d_keep.is_dir()
    rmtree_or_file(d_keep)

    d_gone: Path | None = None
    with pytest.raises(RuntimeError):
        with temp_output_dir(always_clean=True) as d_gone:
            raise RuntimeError("boom")
    assert d_gone is not None and not d_gone.exists()


def test_copyfile_and_copytree_atomic(tmp_path: Path):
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
    # Identical filename in a subfolder yields identical file_mtime_hash.
    same_name_dst = tmp_path / "sub" / "script.sh"
    copyfile_atomic(src, same_name_dst, make_parents=True)
    assert file_mtime_hash(same_name_dst) == file_mtime_hash(src)
    if os.name == "posix":
        assert stat.S_IMODE(dst.stat().st_mode) == 0o755

    # copytree_atomic works on a single file as well as directories.
    file_via_tree = tmp_path / "file_via_tree.sh"
    copytree_atomic(src, file_via_tree)
    assert file_via_tree.read_text() == src.read_text()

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


def test_rmtree_or_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    f = tmp_path / "f.txt"
    f.write_text("x")
    rmtree_or_file(f)
    assert not f.exists()

    d = tmp_path / "dir"
    d.mkdir()
    (d / "child.txt").write_text("y")
    rmtree_or_file(d)
    assert not d.exists()

    rmtree_or_file(tmp_path / "missing", ignore_errors=True)
    with pytest.raises(FileNotFoundError):
        rmtree_or_file(tmp_path / "missing", ignore_errors=False)

    if os.name == "posix":
        # Symlink to directory removes only the link, leaving target intact.
        real = tmp_path / "real"
        real.mkdir()
        (real / "keep.txt").write_text("safe")
        sym = tmp_path / "sym_dir"
        sym.symlink_to(real)
        rmtree_or_file(sym)
        assert not os.path.lexists(sym)
        assert (real / "keep.txt").read_text() == "safe"

        # Broken symlink is removed even when ignore_errors=True.
        broken = tmp_path / "broken_link"
        broken.symlink_to(tmp_path / "does_not_exist")
        rmtree_or_file(broken, ignore_errors=True)
        assert not os.path.lexists(broken)

    locked = tmp_path / "locked.txt"
    locked.write_text("x")

    def fail_unlink(_p: object) -> None:
        raise PermissionError("cannot unlink")

    monkeypatch.setattr("strif.strif.os.unlink", fail_unlink)
    rmtree_or_file(locked, ignore_errors=True)
    with pytest.raises(PermissionError):
        rmtree_or_file(locked, ignore_errors=False)


def test_chmod_native(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if os.name == "posix":
        dash_file = tmp_path / "-leading-dash.txt"
        dash_file.write_text("hi")
        os.chmod(dash_file, 0o755)
        chmod_native(dash_file, "-x")
        assert stat.S_IMODE(dash_file.stat().st_mode) & 0o100 == 0
        chmod_native(dash_file, "a-x")
        assert stat.S_IMODE(dash_file.stat().st_mode) == 0o644
        with pytest.raises(subprocess.CalledProcessError):
            chmod_native(dash_file, "-N")

        sub = tmp_path / "rec"
        sub.mkdir()
        inner = sub / "item.txt"
        inner.write_text("data")
        os.chmod(inner, 0o600)
        chmod_native(sub, "u+r", recursive=True)
        assert stat.S_IMODE(inner.stat().st_mode) & 0o400 == 0o400

    monkeypatch.setattr("strif.strif.os.name", "nt")
    with pytest.raises(NotImplementedError):
        chmod_native(tmp_path / "any.txt", "+x")
