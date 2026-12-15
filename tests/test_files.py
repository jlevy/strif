import ctypes
import errno
import os
import shutil
import stat
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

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

    # Commit failure with backup_suffix restores both destination and any prior backup.
    prior_bak = tmp_path / "existing.txt.bak"
    prior_bak.write_text("older")
    real_path_replace = Path.replace

    def fail_final_dest(self: Path, target: Path) -> Path:
        if target == existing:
            raise OSError(errno.EIO, "simulated commit failure")
        return real_path_replace(self, target)

    bak_failed_tmp: Path | None = None
    monkeypatch.setattr(Path, "replace", fail_final_dest)
    with pytest.raises(OSError, match="simulated commit failure"):
        with atomic_output_file(existing, backup_suffix=".bak") as tmp:
            bak_failed_tmp = tmp
            tmp.write_text("uncommitted")
    monkeypatch.undo()
    assert existing.read_text() == "original"
    assert prior_bak.read_text() == "older"
    assert bak_failed_tmp is not None and not bak_failed_tmp.exists()
    assert not list(tmp_path.glob(".*.old"))

    # Commit failure with force=True over a directory restores the displaced directory.
    dir_dest = tmp_path / "keep_dir"
    dir_dest.mkdir()
    (dir_dest / "child.txt").write_text("intact")
    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated commit failure"):
        with atomic_output_file(dir_dest, force=True) as tmp:
            tmp.write_text("replacement")
    monkeypatch.undo()
    assert (dir_dest / "child.txt").read_text() == "intact"
    assert not list(tmp_path.glob(".*.old"))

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

    # Invalid encoding raises LookupError (not masked by EBADF) and leaves destination unchanged.
    keep = tmp_path / "keep.txt"
    keep.write_text("unchanged")
    with pytest.raises(LookupError):
        atomic_write_text(keep, "t", encoding="bogus-encoding")
    with pytest.raises(LookupError):
        atomic_write_text(keep, "t", encoding="bogus-encoding", mode=0o600)
    assert keep.read_text() == "unchanged"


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

    monkeypatch.setattr(shutil, "copyfile", fail_copy)
    monkeypatch.setattr(shutil, "copyfileobj", fail_copy)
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


def _make_fake_noreplace_cdll(
    hook: Callable[[Path, Path], int | None],
) -> Any:
    """Return a fake `ctypes.CDLL` factory whose `renameatx_np`/`renameat2` calls `hook(src, dst)`.

    If `hook` returns an errno int, sets `ctypes.set_errno(err)` and returns `-1`;
    if `hook` returns `None`, delegates to the real libc syscall.
    """
    real_libc = ctypes.CDLL(None, use_errno=True)
    real_fn_name = "renameatx_np" if sys.platform == "darwin" else "renameat2"
    real_fn: Any = getattr(real_libc, real_fn_name, None)

    class _FakeFn:
        argtypes: list[Any]
        restype: Any

        def __init__(self) -> None:
            self.argtypes = []
            self.restype = None

        def __call__(
            self, src_dfd: int, src_b: bytes, dst_dfd: int, dst_b: bytes, flags: int
        ) -> int:
            err = hook(Path(os.fsdecode(src_b)), Path(os.fsdecode(dst_b)))
            if err is not None:
                ctypes.set_errno(err)
                return -1
            if real_fn is None:
                ctypes.set_errno(errno.ENOTSUP)
                return -1
            real_fn.argtypes = self.argtypes
            real_fn.restype = self.restype
            return int(real_fn(src_dfd, src_b, dst_dfd, dst_b, flags))

    class _FakeLibc:
        renameatx_np: _FakeFn = _FakeFn()
        renameat2: _FakeFn = _FakeFn()

    def _factory(*_args: object, **_kwargs: object) -> _FakeLibc:
        return _FakeLibc()

    return _factory


def _make_entry(path: Path, kind: str, content: str) -> None:
    if kind == "file":
        path.write_text(content)
    else:
        path.mkdir()
        (path / "marker.txt").write_text(content)


def _assert_entry(path: Path, kind: str, content: str) -> None:
    if kind == "file":
        assert path.is_file() and not path.is_symlink()
        assert path.read_text() == content
    else:
        assert path.is_dir() and not path.is_symlink()
        assert (path / "marker.txt").read_text() == content


@pytest.mark.parametrize("prev_kind", ["file", "dir"])
@pytest.mark.parametrize("incoming_kind", ["file", "dir"])
@pytest.mark.parametrize("op", ["copy", "move"])
def test_backup_commit_eio_preserves_all_combinations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    prev_kind: str,
    incoming_kind: str,
    op: str,
):
    src = tmp_path / "item"
    bak = tmp_path / "item.bak"
    _make_entry(src, incoming_kind, "incoming")
    _make_entry(bak, prev_kind, "previous")

    real_replace = Path.replace
    commit_attempted = False

    def fail_final_replace(self: Path, target: Path) -> Path:
        nonlocal commit_attempted
        if target == bak:
            commit_attempted = True
            raise OSError(errno.EIO, "simulated commit EIO")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_final_replace)
    with pytest.raises(OSError) as exc_info:
        if op == "copy":
            copy_to_backup(src, backup_suffix=".bak")
        else:
            move_to_backup(src, backup_suffix=".bak")
    monkeypatch.undo()

    assert exc_info.value.errno == errno.EIO
    assert commit_attempted
    _assert_entry(src, incoming_kind, "incoming")
    _assert_entry(bak, prev_kind, "previous")
    assert not list(tmp_path.glob("*.partial"))
    assert not list(tmp_path.glob(".*.old"))


def test_copy_to_backup_symlink_snapshot_semantics(tmp_path: Path):
    if os.name != "posix":
        pytest.skip("POSIX symlink semantics")

    # Default symlinks=False snapshots a symlinked file so target edits/deletion leave backup intact.
    target = tmp_path / "target.txt"
    target.write_text("v1")
    link = tmp_path / "link.txt"
    link.symlink_to(target)

    bak = copy_to_backup(link, backup_suffix=".bak")
    assert bak is not None and bak.is_file() and not bak.is_symlink()
    target.write_text("v2")
    target.unlink()
    assert bak.read_text() == "v1"

    # Symlinks inside a copied directory tree are also snapshotted by default.
    ext_target = tmp_path / "ext.txt"
    ext_target.write_text("ext-v1")
    src_dir = tmp_path / "dir_with_link"
    src_dir.mkdir()
    (src_dir / "ref.txt").symlink_to(ext_target)

    dir_bak = copy_to_backup(src_dir, backup_suffix=".bak")
    assert dir_bak is not None
    assert not (dir_bak / "ref.txt").is_symlink()
    ext_target.unlink()
    assert (dir_bak / "ref.txt").read_text() == "ext-v1"

    # symlinks=True preserves symlinks (including dangling links); symlinks=False rejects dangling.
    dangling = tmp_path / "dangling"
    dangling.symlink_to("nonexistent_target")
    with pytest.raises(FileNotFoundError):
        copy_to_backup(dangling, backup_suffix=".bak")
    assert not os.path.lexists(tmp_path / "dangling.bak")

    preserved = copy_to_backup(dangling, backup_suffix=".sym", symlinks=True)
    assert preserved is not None and preserved.is_symlink()
    assert os.readlink(preserved) == "nonexistent_target"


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

    monkeypatch.setattr(os, "replace", raise_exdev_for_src)
    move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()
    assert dest.read_text() == "new"
    assert not src.exists()
    assert (tmp_path / "important.txt.bak").read_text() == "precious"

    # Parent creation on fresh nested destination.
    nested_dest = tmp_path / "sub" / "moved.txt"
    move_file(dest, nested_dest, keep_backup=False)
    assert nested_dest.read_text() == "new"


def test_move_file_backup_overlap_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    file_path = tmp_path / "file"
    bak_path = tmp_path / "file.bak"
    file_path.write_text("live")
    bak_path.write_text("backup-src")

    monkeypatch.chdir(tmp_path)
    for src, dst in (
        (Path("file.bak"), Path("file")),
        (bak_path, file_path),
        (Path("file.bak"), file_path),
    ):
        with pytest.raises(ValueError, match="overlaps source"):
            move_file(src, dst, keep_backup=True, backup_suffix=".bak")
        assert file_path.read_text() == "live"
        assert bak_path.read_text() == "backup-src"


@pytest.mark.parametrize("racer_kind", ["file", "dir"])
def test_move_file_exdev_no_clobber_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, racer_kind: str
):
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("mover")

    real_link = os.link
    real_rename = os.rename
    real_replace = os.replace
    real_copyfile = shutil.copyfile
    real_copyfileobj = shutil.copyfileobj
    raced = False

    def exdev_link(s: str | os.PathLike[str], d: str | os.PathLike[str], **kw: Any) -> None:
        if Path(s) == src and Path(d) == dst:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_link(s, d, **kw)

    def exdev_rename(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dst:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_rename(s, d)

    def exdev_replace(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dst:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    def spawn_racer() -> None:
        nonlocal raced
        if not raced:
            raced = True
            _make_entry(dst, racer_kind, "racer-data")

    def racing_copyfileobj(fsrc: Any, fdst: Any, *args: Any, **kwargs: Any) -> None:
        spawn_racer()
        real_copyfileobj(fsrc, fdst, *args, **kwargs)

    def racing_copyfile(s: Any, d: Any, *args: Any, **kwargs: Any) -> Any:
        spawn_racer()
        return real_copyfile(s, d, *args, **kwargs)

    if os.name == "posix":
        monkeypatch.setattr(
            ctypes,
            "CDLL",
            _make_fake_noreplace_cdll(lambda s, d: errno.EXDEV if s == src and d == dst else None),
        )
    else:
        monkeypatch.setattr(os, "rename", exdev_rename)
    monkeypatch.setattr(os, "link", exdev_link)
    monkeypatch.setattr(os, "replace", exdev_replace)
    monkeypatch.setattr(shutil, "copyfileobj", racing_copyfileobj)
    monkeypatch.setattr(shutil, "copyfile", racing_copyfile)

    with pytest.raises(FileExistsError):
        move_file(src, dst, keep_backup=False)
    monkeypatch.undo()

    assert raced
    assert src.read_text() == "mover"
    _assert_entry(dst, racer_kind, "racer-data")
    assert not list(tmp_path.glob("*.partial"))


@pytest.mark.parametrize("failure_stage", ["enospc_copy", "eio_commit"])
@pytest.mark.parametrize("dest_kind", ["file", "dir"])
def test_move_file_exdev_keeps_dest_live_and_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_stage: str,
    dest_kind: str,
):
    src = tmp_path / "src.txt"
    dest = tmp_path / "dest"
    prior_bak = tmp_path / "dest.bak"
    src.write_text("incoming")
    _make_entry(dest, dest_kind, "live-dest")
    prior_bak.write_text("prior-bak")

    real_replace = os.replace
    real_path_replace = Path.replace
    real_copyfile = shutil.copyfile
    real_copyfileobj = shutil.copyfileobj
    dest_seen_live_during_copy = False

    def exdev_replace(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dest:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    def check_live_and_maybe_fail() -> None:
        nonlocal dest_seen_live_during_copy
        _assert_entry(dest, dest_kind, "live-dest")
        dest_seen_live_during_copy = True
        if failure_stage == "enospc_copy":
            raise OSError(errno.ENOSPC, "No space left on device")

    def hook_copyfileobj(fsrc: Any, fdst: Any, *args: Any, **kwargs: Any) -> None:
        check_live_and_maybe_fail()
        real_copyfileobj(fsrc, fdst, *args, **kwargs)

    def hook_copyfile(s: Any, d: Any, *args: Any, **kwargs: Any) -> Any:
        check_live_and_maybe_fail()
        return real_copyfile(s, d, *args, **kwargs)

    def fail_commit(self: Path, target: Path) -> Path:
        if target == dest:
            raise OSError(errno.EIO, "simulated commit EIO")
        return real_path_replace(self, target)

    monkeypatch.setattr(os, "replace", exdev_replace)
    monkeypatch.setattr(shutil, "copyfileobj", hook_copyfileobj)
    monkeypatch.setattr(shutil, "copyfile", hook_copyfile)
    if failure_stage == "eio_commit":
        monkeypatch.setattr(Path, "replace", fail_commit)

    expected_errno = errno.ENOSPC if failure_stage == "enospc_copy" else errno.EIO
    with pytest.raises(OSError) as exc_info:
        move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert exc_info.value.errno == expected_errno
    assert dest_seen_live_during_copy
    assert src.read_text() == "incoming"
    _assert_entry(dest, dest_kind, "live-dest")
    assert prior_bak.read_text() == "prior-bak"
    assert not list(tmp_path.glob("*.partial"))
    assert not list(tmp_path.glob(".*.old"))
    assert not list(tmp_path.glob(".*.bak_tmp"))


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

    # Closing fd and reusing the same fd integer for another file must not close the unrelated fd.
    unrelated = tmp_path / "unrelated.txt"
    unrelated.write_bytes(b"unrelated")
    for raise_exc in (False, True):
        other_fd: int | None = None
        try:
            if raise_exc:
                with pytest.raises(RuntimeError):
                    with temp_output_file(dir=tmp_path, always_clean=True) as (fd_reused, _p):
                        os.close(fd_reused)
                        other_fd = os.open(unrelated, os.O_RDONLY)
                        assert other_fd == fd_reused
                        raise RuntimeError("boom")
            else:
                with temp_output_file(dir=tmp_path) as (fd_reused, _p):
                    os.close(fd_reused)
                    other_fd = os.open(unrelated, os.O_RDONLY)
                    assert other_fd == fd_reused
            assert other_fd is not None
            assert os.fstat(other_fd).st_size == len(b"unrelated")
            assert os.read(other_fd, 16) == b"unrelated"
        finally:
            if other_fd is not None:
                os.close(other_fd)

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
        cur_umask = os.umask(0o022)
        os.umask(cur_umask)
        assert stat.S_IMODE(dst.stat().st_mode) == (0o755 & ~cur_umask)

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


def test_copyfile_atomic_permissions_and_umask(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if os.name != "posix":
        pytest.skip("POSIX permission and umask semantics")

    pub_src = tmp_path / "pub.txt"
    pub_src.write_text("hello")
    os.chmod(pub_src, 0o644)

    priv_src = tmp_path / "priv.txt"
    priv_src.write_text("secret")
    os.chmod(priv_src, 0o600)

    ro_src = tmp_path / "ro.txt"
    ro_src.write_text("readonly")
    target_ns = 1_700_000_000_987_654_321
    os.utime(ro_src, ns=(target_ns, target_ns))
    os.chmod(ro_src, 0o400)

    old_umask = os.umask(0o077)
    try:
        # Default preserve_mode=False masks source bits by process umask (0o644 & ~0o077 -> 0o600).
        masked_dst = tmp_path / "masked.txt"
        copyfile_atomic(pub_src, masked_dst)
        assert stat.S_IMODE(masked_dst.stat().st_mode) == 0o600

        # preserve_mode=True replicates 0o644 even under umask 0o077.
        exact_dst = tmp_path / "exact.txt"
        copyfile_atomic(pub_src, exact_dst, preserve_mode=True)
        assert stat.S_IMODE(exact_dst.stat().st_mode) == 0o644

        # Read-only 0o400 source copies cleanly and preserves nanosecond timestamps.
        ro_dst = tmp_path / "ro_copy.txt"
        copyfile_atomic(ro_src, ro_dst)
        assert ro_dst.read_text() == "readonly"
        assert stat.S_IMODE(ro_dst.stat().st_mode) == 0o400
        assert ro_dst.stat().st_mtime_ns == ro_src.stat().st_mtime_ns

        # Under permissive umask 0o022, a 0o600 source stages privately even when copy fails.
        os.umask(0o022)

        def fail_mid_copy(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("mid-copy failure")

        monkeypatch.setattr(shutil, "copyfileobj", fail_mid_copy)
        priv_dst = tmp_path / "priv_dst.txt"
        with pytest.raises(RuntimeError, match="mid-copy failure"):
            copyfile_atomic(priv_src, priv_dst)
        monkeypatch.undo()

        partials = list(tmp_path.glob("priv_dst.txt*.partial"))
        assert len(partials) == 1
        assert stat.S_IMODE(partials[0].stat().st_mode) == 0o600
    finally:
        os.umask(old_umask)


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

    monkeypatch.setattr(os, "unlink", fail_unlink)
    rmtree_or_file(locked, ignore_errors=True)
    with pytest.raises(PermissionError):
        rmtree_or_file(locked, ignore_errors=False)


def test_chmod_native(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if os.name == "posix":
        dash_file = tmp_path / "-leading-dash.txt"
        dash_file.write_text("hi")
        os.chmod(dash_file, 0o755)
        monkeypatch.chdir(tmp_path)
        rel_dash = Path("-leading-dash.txt")
        chmod_native(rel_dash, "-x")
        assert stat.S_IMODE(dash_file.stat().st_mode) & 0o100 == 0
        chmod_native(rel_dash, "a-x")
        assert stat.S_IMODE(dash_file.stat().st_mode) == 0o644
        with pytest.raises(subprocess.CalledProcessError):
            chmod_native(rel_dash, "-N")

        sub = tmp_path / "rec"
        sub.mkdir()
        inner = sub / "item.txt"
        inner.write_text("data")
        os.chmod(inner, 0o200)
        assert not (stat.S_IMODE(inner.stat().st_mode) & 0o400)
        chmod_native(sub, "u+r", recursive=True)
        assert stat.S_IMODE(inner.stat().st_mode) & 0o400 == 0o400

    monkeypatch.setattr(os, "name", "nt")
    with pytest.raises(NotImplementedError):
        chmod_native(tmp_path / "any.txt", "+x")


@pytest.mark.parametrize("cross_device", [False, True])
def test_move_file_no_clobber_enotsup_and_concurrent_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cross_device: bool
):
    if os.name != "posix":
        pytest.skip("POSIX atomic no-replace rename semantics")

    # Late writer when no-replace rename returns ENOTSUP must never be clobbered (direct & EXDEV).
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("mover")

    def fail_rename(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("overwriting os.rename() must never be called on POSIX")

    def hook_noreplace(s: Path, d: Path) -> int | None:
        if cross_device and s == src and d == dst:
            return errno.EXDEV
        if d == dst:
            dst.write_text("late-writer")
            return errno.ENOTSUP
        return None

    monkeypatch.setattr(os, "rename", fail_rename)
    monkeypatch.setattr(ctypes, "CDLL", _make_fake_noreplace_cdll(hook_noreplace))
    with pytest.raises(FileExistsError):
        move_file(src, dst, keep_backup=False)
    monkeypatch.undo()

    assert src.read_text() == "mover"
    assert dst.read_text() == "late-writer"
    assert not list(tmp_path.glob("*.partial"))

    if cross_device:
        return

    # If both the POSIX no-replace syscall and os.link() return ENOTSUP, fail safely without rename.
    dst_enotsup = tmp_path / "dst_enotsup.txt"

    def link_enotsup(*_args: object, **_kwargs: object) -> None:
        dst_enotsup.write_text("preserved-racer")
        raise OSError(errno.ENOTSUP, "hardlinks unsupported")

    monkeypatch.setattr(os, "rename", fail_rename)
    monkeypatch.setattr(os, "link", link_enotsup)
    monkeypatch.setattr(ctypes, "CDLL", _make_fake_noreplace_cdll(lambda _s, _d: errno.ENOTSUP))
    with pytest.raises(OSError) as exc_info:
        move_file(src, dst_enotsup, keep_backup=False)
    monkeypatch.undo()

    assert exc_info.value.errno == errno.ENOTSUP
    assert src.read_text() == "mover"
    assert dst_enotsup.read_text() == "preserved-racer"

    # Concurrent empty directory appearing at dst_dir must be rejected atomically on POSIX.
    src_dir = tmp_path / "src_dir"
    src_dir.mkdir()
    (src_dir / "item.txt").write_text("dir-payload")
    dst_dir = tmp_path / "dst_dir"
    real_mkdir = Path.mkdir
    raced_dir = False

    def racing_mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        nonlocal raced_dir
        real_mkdir(self, *args, **kwargs)
        if not raced_dir and self == dst_dir.parent:
            raced_dir = True
            real_mkdir(dst_dir)

    monkeypatch.setattr(os, "rename", fail_rename)
    monkeypatch.setattr(Path, "mkdir", racing_mkdir)
    with pytest.raises(FileExistsError):
        move_file(src_dir, dst_dir, keep_backup=False)
    monkeypatch.undo()

    assert raced_dir
    assert (src_dir / "item.txt").read_text() == "dir-payload"
    assert dst_dir.is_dir() and not list(dst_dir.iterdir())

    # Moving a directory to a fresh destination with keep_backup=False succeeds via no-replace syscall.
    fresh_dir = tmp_path / "fresh_dir"
    move_file(src_dir, fresh_dir, keep_backup=False)
    assert not src_dir.exists()
    assert (fresh_dir / "item.txt").read_text() == "dir-payload"


def test_move_file_rejects_self_move_and_follows_parent_symlink_dev(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    src_dir = tmp_path / "self_dir"
    src_dir.mkdir()
    (src_dir / "keep.txt").write_text("intact")

    with pytest.raises(ValueError, match="into itself"):
        move_file(src_dir, src_dir / "sub", keep_backup=True)
    with pytest.raises(ValueError, match="into itself"):
        move_file(src_dir, src_dir / "nested" / "sub", keep_backup=False)
    assert not (src_dir / "nested").exists()
    assert (src_dir / "keep.txt").read_text() == "intact"

    if os.name != "posix":
        return

    # Self-move through a parent symlink with a simulated different symlink st_dev is rejected.
    dir_link = tmp_path / "dir_link"
    dir_link.symlink_to(src_dir)
    real_lstat = os.lstat

    def fake_symlink_dev_lstat(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> Any:
        st = real_lstat(path, *args, **kwargs)
        if Path(path) == dir_link:
            vals = list(st)
            vals[stat.ST_DEV] = st.st_dev + 999
            return os.stat_result(vals)
        return st

    monkeypatch.setattr(os, "lstat", fake_symlink_dev_lstat)
    with pytest.raises(ValueError, match="into itself"):
        move_file(src_dir, dir_link / "sub", keep_backup=True)
    with pytest.raises(ValueError, match="into itself"):
        move_file(src_dir, dir_link / "nested" / "sub", keep_backup=False)
    monkeypatch.undo()

    assert not (src_dir / "nested").exists()
    assert (src_dir / "keep.txt").read_text() == "intact"

    # same_device follows symlinks on dest_path.parent (os.stat), avoiding bogus cross-device copies.
    target_dir = tmp_path / "real_target"
    target_dir.mkdir()
    target_link = tmp_path / "target_link"
    target_link.symlink_to(target_dir)
    src_file = tmp_path / "file.txt"
    src_file.write_text("fast-move")

    def fake_target_link_lstat(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> Any:
        st = real_lstat(path, *args, **kwargs)
        if Path(path) == target_link:
            vals = list(st)
            vals[stat.ST_DEV] = st.st_dev + 999
            return os.stat_result(vals)
        return st

    def forbid_copy(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("same-device move through parent symlink must not copy")

    monkeypatch.setattr(os, "lstat", fake_target_link_lstat)
    monkeypatch.setattr(shutil, "copyfileobj", forbid_copy)
    move_file(src_file, target_link / "moved.txt", keep_backup=False)
    monkeypatch.undo()

    assert not src_file.exists()
    assert (target_dir / "moved.txt").read_text() == "fast-move"


@pytest.mark.parametrize("kind", ["file", "symlink"])
def test_move_file_no_clobber_unlink_failure_preserves_competing_dest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
):
    if os.name != "posix":
        pytest.skip("POSIX fallback link/symlink + unlink path")

    src = tmp_path / "src"
    dst = tmp_path / "dst"
    if kind == "file":
        src.write_text("orig")
    else:
        src.symlink_to("orig_target")

    real_unlink = os.unlink

    def racing_fail_unlink(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> None:
        p = Path(path)
        if p == src or (p.name.startswith(".src.") and p.name.endswith(".rm")):
            competing = tmp_path / "competing"
            competing.write_text("competing-writer")
            os.replace(competing, dst)
            raise PermissionError(errno.EACCES, "cannot unlink src", str(src))
        real_unlink(path, *args, **kwargs)

    # Simulate ENOTSUP on the direct no-replace syscall to exercise the 2-step fallback path.
    monkeypatch.setattr(
        ctypes,
        "CDLL",
        _make_fake_noreplace_cdll(lambda s, d: errno.ENOTSUP if s == src and d == dst else None),
    )
    monkeypatch.setattr(os, "unlink", racing_fail_unlink)
    with pytest.raises(PermissionError):
        move_file(src, dst, keep_backup=False)
    monkeypatch.undo()

    assert os.path.lexists(src)
    assert dst.is_file() and not dst.is_symlink()
    assert dst.read_text() == "competing-writer"
    assert not list(tmp_path.glob(".*.rm"))


@pytest.mark.parametrize("orig_kind", ["file", "dir"])
def test_move_file_exdev_source_substituted_with_dir_not_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, orig_kind: str
):
    src = tmp_path / "src_item"
    dst = tmp_path / "dst_item"
    _make_entry(src, orig_kind, "original-payload")

    real_replace = os.replace
    real_copyfile = shutil.copyfile
    real_copyfileobj = shutil.copyfileobj
    substituted = False

    def exdev_replace(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dst:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    def substitute_source() -> None:
        nonlocal substituted
        if not substituted:
            substituted = True
            # Move original src aside rather than unlinking so the OS cannot reuse its inode.
            real_replace(src, tmp_path / "old_src_holder")
            src.mkdir()
            (src / "precious.txt").write_text("do-not-delete")

    def hook_copyfileobj(fsrc: Any, fdst: Any, *args: Any, **kwargs: Any) -> None:
        real_copyfileobj(fsrc, fdst, *args, **kwargs)
        substitute_source()

    def hook_copyfile(s: Any, d: Any, *args: Any, **kwargs: Any) -> Any:
        res = real_copyfile(s, d, *args, **kwargs)
        substitute_source()
        return res

    monkeypatch.setattr(os, "replace", exdev_replace)
    monkeypatch.setattr(shutil, "copyfileobj", hook_copyfileobj)
    monkeypatch.setattr(shutil, "copyfile", hook_copyfile)

    with pytest.raises(OSError, match="Source changed"):
        move_file(src, dst, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert substituted
    _assert_entry(dst, orig_kind, "original-payload")
    assert src.is_dir() and (src / "precious.txt").read_text() == "do-not-delete"
    assert not list(tmp_path.glob(".*.rm"))


@pytest.mark.parametrize("dest_kind", ["file", "dir"])
def test_move_file_backup_prep_failure_leaves_all_paths_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dest_kind: str
):
    src = tmp_path / "src.txt"
    dest = tmp_path / "dest"
    prior_bak = tmp_path / "dest.bak"
    src.write_text("incoming")
    _make_entry(dest, dest_kind, "live-dest")
    prior_bak.write_text("prior-bak")

    real_replace = Path.replace

    def fail_backup_rename(self: Path, target: Path) -> Path:
        if target == prior_bak:
            raise OSError(errno.EIO, "backup rename EIO")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_backup_rename)
    with pytest.raises(OSError) as exc_info:
        move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert exc_info.value.errno == errno.EIO
    assert src.read_text() == "incoming"
    _assert_entry(dest, dest_kind, "live-dest")
    assert prior_bak.read_text() == "prior-bak"
    assert not list(tmp_path.glob(".*.bak_tmp"))
    assert not list(tmp_path.glob(".*.old"))

    # Too-long backup suffix fails before consuming src or displacing dest.
    with pytest.raises(OSError):
        move_file(src, dest, keep_backup=True, backup_suffix=".b" * 300)
    assert src.read_text() == "incoming"
    _assert_entry(dest, dest_kind, "live-dest")
    assert not list(tmp_path.glob(".*.bak_tmp"))
    assert not list(tmp_path.glob(".*.old"))


def test_move_file_rollback_double_fault_reports_recovery_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    src = tmp_path / "src.txt"
    dest = tmp_path / "dest.txt"
    prior_bak = tmp_path / "dest.txt.bak"
    src.write_text("incoming")
    dest.write_text("live")
    prior_bak.write_text("older")

    real_replace = os.replace
    real_rename = os.rename

    def fail_commit_replace(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dest:
            raise OSError(errno.EIO, "commit failed")
        real_replace(s, d)

    def fail_rollback_rename(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(d) == prior_bak and Path(s).name.endswith(".old"):
            raise OSError(errno.EACCES, "rollback blocked")
        real_rename(s, d)

    monkeypatch.setattr(os, "replace", fail_commit_replace)
    if os.name == "posix":
        monkeypatch.setattr(
            ctypes,
            "CDLL",
            _make_fake_noreplace_cdll(
                lambda s, d: errno.EACCES if d == prior_bak and s.name.endswith(".old") else None
            ),
        )
    else:
        monkeypatch.setattr(os, "rename", fail_rollback_rename)
    with pytest.raises(OSError, match="surviving recovery paths") as exc_info:
        move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert isinstance(exc_info.value.__cause__, OSError)
    assert exc_info.value.__cause__.errno == errno.EIO
    assert src.read_text() == "incoming"
    assert dest.read_text() == "live"
    old_files = list(tmp_path.glob(".dest.txt.bak.*.old"))
    assert len(old_files) == 1 and old_files[0].read_text() == "older"


def test_copyfile_atomic_rejects_fifo_without_blocking(tmp_path: Path):
    if os.name != "posix" or not hasattr(os, "mkfifo"):
        pytest.skip("POSIX FIFO semantics")

    fifo = tmp_path / "named_pipe"
    os.mkfifo(fifo)
    fifo_link = tmp_path / "pipe_link"
    fifo_link.symlink_to(fifo)

    for fn in (
        lambda: copyfile_atomic(fifo, tmp_path / "out1"),
        lambda: copyfile_atomic(fifo_link, tmp_path / "out2"),
        lambda: copytree_atomic(fifo, tmp_path / "out3"),
        lambda: copy_to_backup(fifo_link, backup_suffix=".bak"),
    ):
        caught: list[BaseException] = []

        def run(target_fn: Any = fn, box: list[BaseException] = caught) -> None:
            try:
                target_fn()
            except BaseException as exc:
                box.append(exc)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout=2.0)
        assert not worker.is_alive(), "FIFO copy blocked instead of failing fast"
        assert len(caught) == 1 and isinstance(caught[0], shutil.SpecialFileError)

    assert not list(tmp_path.glob("*.partial"))


def test_move_file_hardlink_aliases(tmp_path: Path):
    # Hard-linked target and target.bak replaces target cleanly without leaving .bak_tmp.
    src = tmp_path / "src.txt"
    target = tmp_path / "target.txt"
    bak = tmp_path / "target.txt.bak"
    src.write_text("v2")
    target.write_text("v1")
    os.link(target, bak)

    move_file(src, target, keep_backup=True, backup_suffix=".bak")
    assert not src.exists()
    assert target.read_text() == "v2"
    assert bak.read_text() == "v1"
    assert not list(tmp_path.glob(".*.bak_tmp"))
    assert not list(tmp_path.glob(".*.old"))

    # Hard-linked src and dst: keep_backup=False refuses; keep_backup=True backs up and removes src.
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("shared")
    os.link(a, b)

    with pytest.raises(FileExistsError):
        move_file(a, b, keep_backup=False)
    assert a.read_text() == "shared" and b.read_text() == "shared"

    move_file(a, b, keep_backup=True, backup_suffix=".bak")
    assert not a.exists()
    assert b.read_text() == "shared"
    assert (tmp_path / "b.txt.bak").read_text() == "shared"
    assert not list(tmp_path.glob(".*.bak_tmp"))
    assert not list(tmp_path.glob(".*.old"))

    # When src, dst, and dst.bak all hard-link the same inode, src is still removed cleanly.
    a2 = tmp_path / "a2.txt"
    os.link(b, a2)
    move_file(a2, b, keep_backup=True, backup_suffix=".bak")
    assert not a2.exists()
    assert b.read_text() == "shared"
    assert (tmp_path / "b.txt.bak").read_text() == "shared"
    assert not list(tmp_path.glob(".*.bak_tmp"))


@pytest.mark.parametrize("open_flags", [os.O_RDONLY, os.O_RDWR])
@pytest.mark.parametrize("raise_exc", [False, True])
def test_temp_output_file_same_path_reopen_ofd_guard(
    tmp_path: Path, open_flags: int, raise_exc: bool
):
    if sys.platform == "win32":
        pytest.skip("POSIX Open File Description semantics")
    import fcntl

    reopened_fd: int | None = None
    fl_before: int | None = None
    try:
        if raise_exc:
            with pytest.raises(RuntimeError, match="boom"):
                with temp_output_file(dir=tmp_path, always_clean=True) as (fd, path):
                    os.write(fd, b"same-path-ofd")
                    os.close(fd)
                    reopened_fd = os.open(path, open_flags)
                    assert reopened_fd == fd
                    fl_before = fcntl.fcntl(reopened_fd, fcntl.F_GETFL)
                    raise RuntimeError("boom")
        else:
            with temp_output_file(dir=tmp_path) as (fd, path):
                os.write(fd, b"same-path-ofd")
                os.close(fd)
                reopened_fd = os.open(path, open_flags)
                assert reopened_fd == fd
                fl_before = fcntl.fcntl(reopened_fd, fcntl.F_GETFL)

        assert reopened_fd is not None and fl_before is not None
        assert os.fstat(reopened_fd).st_size == len(b"same-path-ofd")
        assert os.read(reopened_fd, 32) == b"same-path-ofd"
        assert fcntl.fcntl(reopened_fd, fcntl.F_GETFL) == fl_before
    finally:
        if reopened_fd is not None:
            os.close(reopened_fd)


def test_move_file_backup_ancestor_overlap_rejected(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "item").write_text("live")
    data_bak = tmp_path / "data.bak"
    data_bak.mkdir()
    (data_bak / "item").write_text("only-restore-copy")
    (data_bak / "nested").mkdir()
    (data_bak / "nested" / "deep").write_text("deep-copy")

    for src in (data_bak / "item", data_bak / "nested" / "deep"):
        with pytest.raises(ValueError, match="overlaps source"):
            move_file(src, data, keep_backup=True, backup_suffix=".bak")
        assert (data / "item").read_text() == "live"
        assert (data_bak / "item").read_text() == "only-restore-copy"
        assert (data_bak / "nested" / "deep").read_text() == "deep-copy"
        assert not list(tmp_path.glob(".*.old"))

    if os.name == "posix":
        # Symlinked parent alias into data.bak must also be rejected before any mutation.
        alias = tmp_path / "alias"
        alias.symlink_to(data_bak)
        with pytest.raises(ValueError, match="overlaps source"):
            move_file(alias / "item", data, keep_backup=True, backup_suffix=".bak")
        assert (data / "item").read_text() == "live"
        assert (data_bak / "item").read_text() == "only-restore-copy"

        # Backup path itself being a symlink to a directory containing src must be rejected.
        real_store = tmp_path / "real_store"
        real_store.mkdir()
        (real_store / "item").write_text("stored")
        other = tmp_path / "other"
        other.write_text("other-live")
        other_bak = tmp_path / "other.bak"
        other_bak.symlink_to(real_store)
        with pytest.raises(ValueError, match="overlaps source"):
            move_file(other_bak / "item", other, keep_backup=True, backup_suffix=".bak")
        assert other.read_text() == "other-live"
        assert (real_store / "item").read_text() == "stored"
        assert other_bak.is_symlink()


@pytest.mark.parametrize("cross_device", [False, True])
def test_move_file_no_clobber_concurrent_source_replacement_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cross_device: bool
):
    if not cross_device and os.name != "posix":
        pytest.skip("Windows same-device os.rename is single-step atomic")

    # On POSIX same-device fast path, keep_backup=False uses a single atomic rename with no unlink.
    if not cross_device and os.name == "posix":
        fast_src = tmp_path / "fast_src.txt"
        fast_dst = tmp_path / "fast_dst.txt"
        fast_src.write_text("atomic-payload")

        def forbid_unlink(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("single-step no-replace rename must not call os.unlink")

        monkeypatch.setattr(os, "unlink", forbid_unlink)
        move_file(fast_src, fast_dst, keep_backup=False)
        monkeypatch.undo()
        assert not fast_src.exists()
        assert fast_dst.read_text() == "atomic-payload"

    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("initial")

    real_rename = os.rename
    replaced = False

    def racing_rename(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        nonlocal replaced
        sp, dp = Path(s), Path(d)
        if cross_device and os.name == "nt" and sp == src and dp == dst:
            raise OSError(errno.EXDEV, "Cross-device link")
        if (
            not replaced
            and sp == src
            and dp.name.startswith(".src.txt.")
            and dp.name.endswith(".rm")
        ):
            replaced = True
            # Replace src atomically with a distinct inode right before cleanup claims it.
            writer_tmp = tmp_path / "writer.tmp"
            writer_tmp.write_text("new writer")
            os.replace(writer_tmp, src)
        real_rename(s, d)

    if os.name == "posix":
        inject_err = errno.EXDEV if cross_device else errno.ENOTSUP
        monkeypatch.setattr(
            ctypes,
            "CDLL",
            _make_fake_noreplace_cdll(lambda s, d: inject_err if s == src and d == dst else None),
        )
    monkeypatch.setattr(os, "rename", racing_rename)

    with pytest.raises(OSError, match="Source changed"):
        move_file(src, dst, keep_backup=False)
    monkeypatch.undo()

    assert replaced
    assert dst.read_text() == "initial"
    assert src.read_text() == "new writer"
    assert not list(tmp_path.glob(".*.rm"))
    assert not list(tmp_path.glob("*.partial"))

    # If a third writer occupies src before the displaced replacement can be restored,
    # preserve both the third writer at src and the second writer at the claimed .rm path.
    if cross_device:
        src3 = tmp_path / "src3.txt"
        dst3 = tmp_path / "dst3.txt"
        src3.write_text("initial3")
        raced_second = False
        raced_third = False

        def triple_race_rename(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            nonlocal raced_second, raced_third
            sp, dp = Path(s), Path(d)
            if os.name == "nt" and sp == src3 and dp == dst3:
                raise OSError(errno.EXDEV, "Cross-device link")
            if (
                not raced_second
                and sp == src3
                and dp.name.startswith(".src3.txt.")
                and dp.name.endswith(".rm")
            ):
                raced_second = True
                w2 = tmp_path / "w2.tmp"
                w2.write_text("second writer")
                os.replace(w2, src3)
                real_rename(s, d)
                # Third writer arrives at src3 before restore runs.
                src3.write_text("third writer")
                raced_third = True
                return
            real_rename(s, d)

        if os.name == "posix":
            monkeypatch.setattr(
                ctypes,
                "CDLL",
                _make_fake_noreplace_cdll(
                    lambda s, d: errno.EXDEV if s == src3 and d == dst3 else None
                ),
            )
        monkeypatch.setattr(os, "rename", triple_race_rename)
        with pytest.raises(OSError, match="preserved displaced entry") as exc_info:
            move_file(src3, dst3, keep_backup=False)
        monkeypatch.undo()

        assert raced_second and raced_third
        assert exc_info.value.errno == errno.EEXIST
        assert dst3.read_text() == "initial3"
        assert src3.read_text() == "third writer"
        rm_files = list(tmp_path.glob(".src3.txt.*.rm"))
        assert len(rm_files) == 1 and rm_files[0].read_text() == "second writer"
        assert rm_files[0].name in str(exc_info.value)


@pytest.mark.parametrize("keep_backup", [False, True])
def test_move_file_exdev_dir_preserves_concurrent_additions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keep_backup: bool
):
    src_dir = tmp_path / "source"
    dst_dir = tmp_path / "dest"
    src_dir.mkdir()
    (src_dir / "initial").write_text("initial")
    (src_dir / "sub").mkdir()
    (src_dir / "sub" / "nested").write_text("nested")

    real_replace = os.replace
    real_rename = os.rename
    real_copyfile = shutil.copyfile
    real_copyfileobj = shutil.copyfileobj
    added_new = False

    def exdev_replace(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src_dir and Path(d) == dst_dir:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    def exdev_rename(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src_dir and Path(d) == dst_dir:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_rename(s, d)

    def add_late_file() -> None:
        nonlocal added_new
        if not added_new:
            added_new = True
            (src_dir / "new").write_text("new writer")

    def hook_copyfileobj(fsrc: Any, fdst: Any, *args: Any, **kwargs: Any) -> None:
        real_copyfileobj(fsrc, fdst, *args, **kwargs)
        add_late_file()

    def hook_copyfile(s: Any, d: Any, *args: Any, **kwargs: Any) -> Any:
        res = real_copyfile(s, d, *args, **kwargs)
        add_late_file()
        return res

    if os.name == "posix":
        monkeypatch.setattr(
            ctypes,
            "CDLL",
            _make_fake_noreplace_cdll(
                lambda s, d: errno.EXDEV if s == src_dir and d == dst_dir else None
            ),
        )
    else:
        monkeypatch.setattr(os, "rename", exdev_rename)
    monkeypatch.setattr(os, "replace", exdev_replace)
    monkeypatch.setattr(shutil, "copyfileobj", hook_copyfileobj)
    monkeypatch.setattr(shutil, "copyfile", hook_copyfile)

    with pytest.raises(OSError, match="Source changed") as exc_info:
        move_file(src_dir, dst_dir, keep_backup=keep_backup, backup_suffix=".bak")
    monkeypatch.undo()

    assert added_new
    assert exc_info.value.errno == errno.ENOTEMPTY
    assert (dst_dir / "initial").read_text() == "initial"
    assert (dst_dir / "sub" / "nested").read_text() == "nested"
    assert (src_dir / "new").read_text() == "new writer"
    assert not (src_dir / "initial").exists()
    assert not (src_dir / "sub").exists()
    assert not list(tmp_path.glob(".*.rm"))


@pytest.mark.parametrize("dest_kind", ["file", "dir"])
def test_move_file_rollback_preserves_concurrent_backup_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dest_kind: str
):
    src = tmp_path / "src"
    dest = tmp_path / "dest"
    dest_bak = tmp_path / "dest.bak"
    src.write_text("input")
    _make_entry(dest, dest_kind, "live")
    dest_bak.write_text("prior-bak")

    real_replace = os.replace

    def race_and_fail_commit(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dest:
            # Concurrent writer replaces dest.bak with a distinct inode before commit fails.
            if dest_kind == "dir":
                real_replace(dest_bak, tmp_path / "displaced_by_other_writer")
            new_bak = tmp_path / "concurrent_writer.tmp"
            new_bak.write_text("new writer")
            real_replace(new_bak, dest_bak)
            raise OSError(errno.EIO, "simulated commit EIO")
        real_replace(s, d)

    monkeypatch.setattr(os, "replace", race_and_fail_commit)
    with pytest.raises(OSError) as exc_info:
        move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert isinstance(exc_info.value.__cause__, OSError)
    assert exc_info.value.__cause__.errno == errno.EIO
    assert src.read_text() == "input"
    if dest_kind == "file":
        assert dest.read_text() == "live"
    assert dest_bak.read_text() == "new writer"
    old_files = list(tmp_path.glob(".dest.bak.*.old"))
    assert len(old_files) == 1 and old_files[0].read_text() == "prior-bak"
    assert old_files[0].name in str(exc_info.value)
    assert not list(tmp_path.glob(".*.rm"))
    assert not list(tmp_path.glob(".*.bak_tmp"))


def test_nul_byte_paths_rejected_before_fs_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    src_dir = tmp_path / "src_dir"
    src_dir.mkdir()
    (src_dir / "item.txt").write_text("payload")
    src_file = tmp_path / "src.txt"
    src_file.write_text("file-payload")

    def forbid_cdll(*_args: object, **_kwargs: object) -> Any:
        raise AssertionError("ctypes.CDLL must not be touched for paths with embedded NUL bytes")

    monkeypatch.setattr(ctypes, "CDLL", forbid_cdll)

    with pytest.raises(ValueError, match="null byte"):
        move_file(src_dir, tmp_path / "dest\x00ignored", keep_backup=False)
    assert (src_dir / "item.txt").read_text() == "payload"
    assert not os.path.lexists(tmp_path / "dest")

    with pytest.raises(ValueError, match="null byte"):
        move_file(tmp_path / "src\x00ignored", tmp_path / "dest2", keep_backup=False)

    # Rejection must happen before creating parent directories.
    with pytest.raises(ValueError, match="null byte"):
        move_file(src_file, tmp_path / "never_created" / "dest\x00ignored", keep_backup=False)
    assert src_file.read_text() == "file-payload"
    assert not (tmp_path / "never_created").exists()

    with pytest.raises(ValueError, match="null byte"):
        with atomic_output_file(tmp_path / "never_atomic" / "out\x00ignored", make_parents=True):
            pass
    assert not (tmp_path / "never_atomic").exists()

    with pytest.raises(ValueError, match="null byte"):
        move_to_backup(tmp_path / "bad\x00name")
    with pytest.raises(ValueError, match="null byte"):
        copy_to_backup(tmp_path / "bad\x00name")

    # Defense in depth: _rename_noreplace_posix itself rejects NUL bytes before touching ctypes.
    import strif.strif as strif_mod

    with pytest.raises(ValueError, match="null byte"):
        strif_mod._rename_noreplace_posix(  # pyright: ignore[reportPrivateUsage]
            src_dir, tmp_path / "dest\x00ignored"
        )
    assert not os.path.lexists(tmp_path / "dest")
