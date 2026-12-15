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
    clean_alphanum,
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
        if target == dest and self != src:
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

        monkeypatch.setattr(shutil, "copyfile", fail_mid_copy)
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
    monkeypatch.setattr(shutil, "copyfile", forbid_copy)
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
        if Path(path) == src:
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
    assert not list(tmp_path.glob(".*.old"))

    # Too-long backup suffix fails before consuming src or displacing dest.
    with pytest.raises(OSError):
        move_file(src, dest, keep_backup=True, backup_suffix=".b" * 300)
    assert src.read_text() == "incoming"
    _assert_entry(dest, dest_kind, "live-dest")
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


def test_move_file_hardlink_aliases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Hard-linked target and target.bak replaces target cleanly without leaving recovery siblings.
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
    assert not list(tmp_path.glob(".*.old"))
    assert not list(tmp_path.glob("*.partial"))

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
    assert not list(tmp_path.glob(".*.old"))
    assert not list(tmp_path.glob("*.partial"))

    # When src, dst, and dst.bak all hard-link the same inode, src is still removed cleanly.
    a2 = tmp_path / "a2.txt"
    os.link(b, a2)
    move_file(a2, b, keep_backup=True, backup_suffix=".bak")
    assert not a2.exists()
    assert b.read_text() == "shared"
    assert (tmp_path / "b.txt.bak").read_text() == "shared"
    assert not list(tmp_path.glob(".*.old"))

    # Hard-linked src and dst also succeed by falling back to copy when os.link raises ENOTSUP.
    c1, c2 = tmp_path / "c1.txt", tmp_path / "c2.txt"
    c1.write_text("copied-bak")
    os.link(c1, c2)

    def link_enotsup(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.ENOTSUP, "hardlinks unsupported")

    monkeypatch.setattr(os, "link", link_enotsup)
    move_file(c1, c2, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()
    assert not c1.exists()
    assert c2.read_text() == "copied-bak"
    assert (tmp_path / "c2.txt.bak").read_text() == "copied-bak"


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


def test_move_file_no_clobber_single_step_atomic_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    if os.name != "posix":
        pytest.skip("POSIX single-step no-replace rename fast path")

    # On POSIX same-device fast path, keep_backup=False uses a single atomic rename with no unlink.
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
    assert not dest.exists()
    assert dest_bak.read_text() == "new writer"
    old_files = list(tmp_path.glob(".dest.bak.*.old"))
    assert len(old_files) == 1 and old_files[0].read_text() == "prior-bak"
    assert old_files[0].name in str(exc_info.value)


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


@pytest.mark.parametrize(
    "case",
    [
        "same_device_file",
        "same_device_dir",
        "exdev_file",
        "atomic_write_text_backup",
        "dir_replace_force",
        "same_inode_hardlink",
    ],
)
def test_commit_interrupt_after_rename_preserves_commit_and_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
):
    real_replace = os.replace
    real_unlink = os.unlink

    if case == "same_device_file":
        src, dest, bak = tmp_path / "src.txt", tmp_path / "dest.txt", tmp_path / "dest.txt.bak"
        src.write_text("new-content")
        dest.write_text("old-content")
        bak.write_text("older-bak")

        def interrupt_after_commit(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            real_replace(s, d)
            if Path(s) == src and Path(d) == dest:
                raise KeyboardInterrupt("post-commit interrupt")

        monkeypatch.setattr(os, "replace", interrupt_after_commit)
        with pytest.raises(KeyboardInterrupt, match="post-commit interrupt"):
            move_file(src, dest, keep_backup=True, backup_suffix=".bak")
        monkeypatch.undo()

        assert not src.exists()
        assert dest.read_text() == "new-content"
        assert bak.read_text() == "old-content"

    elif case == "same_device_dir":
        src, dest, bak = tmp_path / "src_dir", tmp_path / "dest_dir", tmp_path / "dest_dir.bak"
        _make_entry(src, "dir", "new-dir")
        _make_entry(dest, "dir", "old-dir")
        _make_entry(bak, "dir", "older-dir")

        def interrupt_after_dir(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            real_replace(s, d)
            if Path(s) == src and Path(d) == dest:
                raise KeyboardInterrupt("post-commit dir interrupt")

        monkeypatch.setattr(os, "replace", interrupt_after_dir)
        with pytest.raises(KeyboardInterrupt, match="post-commit dir interrupt"):
            move_file(src, dest, keep_backup=True, backup_suffix=".bak")
        monkeypatch.undo()

        assert not src.exists()
        _assert_entry(dest, "dir", "new-dir")
        _assert_entry(bak, "dir", "old-dir")

    elif case == "exdev_file":
        src, dest, bak = tmp_path / "src.txt", tmp_path / "dest.txt", tmp_path / "dest.txt.bak"
        src.write_text("exdev-new")
        dest.write_text("exdev-old")
        bak.write_text("exdev-older")

        def exdev_then_interrupt(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            sp, dp = Path(s), Path(d)
            if sp == src and dp == dest:
                raise OSError(errno.EXDEV, "Cross-device link")
            real_replace(s, d)
            if dp == dest and sp != src:
                raise KeyboardInterrupt("post-commit exdev interrupt")

        monkeypatch.setattr(os, "replace", exdev_then_interrupt)
        with pytest.raises(KeyboardInterrupt, match="post-commit exdev interrupt"):
            move_file(src, dest, keep_backup=True, backup_suffix=".bak")
        monkeypatch.undo()

        assert dest.read_text() == "exdev-new"
        assert bak.read_text() == "exdev-old"

    elif case == "atomic_write_text_backup":
        dest, bak = tmp_path / "out.txt", tmp_path / "out.txt.bak"
        dest.write_text("before")
        bak.write_text("prior")

        def interrupt_atomic(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            real_replace(s, d)
            if Path(d) == dest:
                raise KeyboardInterrupt("post-commit atomic interrupt")

        monkeypatch.setattr(os, "replace", interrupt_atomic)
        with pytest.raises(KeyboardInterrupt, match="post-commit atomic interrupt"):
            atomic_write_text(dest, "after", backup_suffix=".bak")
        monkeypatch.undo()

        assert dest.read_text() == "after"
        assert bak.read_text() == "before"

    elif case == "dir_replace_force":
        dest = tmp_path / "live_dir"
        _make_entry(dest, "dir", "old-dir")

        def interrupt_force(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            real_replace(s, d)
            if Path(d) == dest:
                raise KeyboardInterrupt("post-commit force interrupt")

        monkeypatch.setattr(os, "replace", interrupt_force)
        with pytest.raises(KeyboardInterrupt, match="post-commit force interrupt"):
            with atomic_output_file(dest, force=True) as tmp:
                tmp.write_text("replaced-by-file")
        monkeypatch.undo()

        assert dest.is_file() and dest.read_text() == "replaced-by-file"

    else:
        src, dest, bak = tmp_path / "a.txt", tmp_path / "b.txt", tmp_path / "b.txt.bak"
        src.write_text("shared")
        os.link(src, dest)

        def interrupt_unlink(p: str | os.PathLike[str], *args: Any, **kwargs: Any) -> None:
            real_unlink(p, *args, **kwargs)
            if Path(p) == src:
                raise KeyboardInterrupt("post-unlink interrupt")

        monkeypatch.setattr(os, "unlink", interrupt_unlink)
        with pytest.raises(KeyboardInterrupt, match="post-unlink interrupt"):
            move_file(src, dest, keep_backup=True, backup_suffix=".bak")
        monkeypatch.undo()

        assert not src.exists()
        assert dest.read_text() == "shared"
        assert bak.read_text() == "shared"

    assert not list(tmp_path.glob(".*.old"))
    assert not list(tmp_path.glob("*.partial"))


def test_interrupt_during_rollback_never_replaced_by_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Case 1: Interrupt right after dest -> backup_path rolls back cleanly and re-raises KeyboardInterrupt.
    src, dest, bak = tmp_path / "src.txt", tmp_path / "dest.txt", tmp_path / "dest.txt.bak"
    src.write_text("incoming")
    dest.write_text("live")
    bak.write_text("prior")
    real_replace = os.replace

    def interrupt_after_backup_move(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        real_replace(s, d)
        if Path(s) == dest and Path(d) == bak:
            raise KeyboardInterrupt("backup-step interrupt")

    monkeypatch.setattr(os, "replace", interrupt_after_backup_move)
    with pytest.raises(KeyboardInterrupt, match="backup-step interrupt"):
        move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert src.read_text() == "incoming"
    assert dest.read_text() == "live"
    assert bak.read_text() == "prior"
    assert not list(tmp_path.glob(".*.old"))

    # Case 2: Interrupt when rollback cannot restore (dest concurrently occupied) keeps KeyboardInterrupt
    # and attaches surviving recovery paths via add_note() instead of raising OSError.
    def interrupt_and_occupy(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        real_replace(s, d)
        if Path(s) == dest and Path(d) == bak:
            dest.write_text("racer")
            raise KeyboardInterrupt("occupied-rollback interrupt")

    monkeypatch.setattr(os, "replace", interrupt_and_occupy)
    with pytest.raises(KeyboardInterrupt, match="occupied-rollback interrupt") as exc_info:
        move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    notes = "\n".join(getattr(exc_info.value, "__notes__", []))
    assert "surviving recovery paths" in notes
    assert dest.read_text() == "racer"
    assert bak.read_text() == "live"
    old_files = list(tmp_path.glob(".dest.txt.bak.*.old"))
    assert len(old_files) == 1 and old_files[0].read_text() == "prior"
    assert old_files[0].name in notes

    # Case 3: Interrupt right after final commit when a racer immediately recreates src
    # still detects commit took effect (dest pins src's inode) and preserves dest + backup + racer.
    src3, dest3, bak3 = tmp_path / "src3.txt", tmp_path / "dest3.txt", tmp_path / "dest3.txt.bak"
    src3.write_text("committed")
    dest3.write_text("old3")
    bak3.write_text("older3")

    def commit_recreate_src_interrupt(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        real_replace(s, d)
        if Path(s) == src3 and Path(d) == dest3:
            src3.write_text("recreated-src")
            raise KeyboardInterrupt("post-commit recreated-src interrupt")

    monkeypatch.setattr(os, "replace", commit_recreate_src_interrupt)
    with pytest.raises(KeyboardInterrupt, match="post-commit recreated-src interrupt"):
        move_file(src3, dest3, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()
    assert dest3.read_text() == "committed"
    assert bak3.read_text() == "old3"
    assert src3.read_text() == "recreated-src"
    assert not list(tmp_path.glob(".dest3.*.old"))


def test_restore_through_link_out_of_backup(tmp_path: Path):
    if os.name != "posix":
        pytest.skip("POSIX symlink semantics")

    live, backup = tmp_path / "data", tmp_path / "data.bak"
    source, other = tmp_path / "source", tmp_path / "other"
    for folder in (live, backup, source, other):
        folder.mkdir()
    (backup / "link").symlink_to(source, target_is_directory=True)
    (live / "link").symlink_to(other, target_is_directory=True)
    (source / "file").write_text("restore me")
    (other / "file").write_text("unrelated")

    with pytest.raises(ValueError, match="overlaps source"):
        move_file(backup / "link" / "file", live, backup_suffix=".bak")
    assert (source / "file").read_text() == "restore me"
    assert (other / "file").read_text() == "unrelated"
    assert live.is_dir() and backup.is_dir()
    assert not list(tmp_path.glob(".*.old"))


@pytest.mark.parametrize("cross_device", [False, True])
def test_move_file_rejects_source_traversing_dest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cross_device: bool
):
    if os.name != "posix":
        pytest.skip("POSIX symlink semantics")

    source = tmp_path / "source"
    source.mkdir()
    (source / "f").write_text("payload")
    lm = tmp_path / "lm"
    lm.symlink_to(source, target_is_directory=True)

    real_replace = os.replace
    if cross_device:

        def exdev_replace(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            if Path(d) == lm:
                raise OSError(errno.EXDEV, "Cross-device link")
            real_replace(s, d)

        monkeypatch.setattr(os, "replace", exdev_replace)

    with pytest.raises(ValueError, match="overlaps source"):
        move_file(lm / "f", lm, backup_suffix=".bak")
    monkeypatch.undo()

    assert lm.is_symlink() and Path(os.readlink(lm)) == source
    assert (source / "f").read_text() == "payload"
    assert not os.path.lexists(tmp_path / "lm.bak")

    # Source inside a real destination directory (directly or via symlink alias) is also rejected.
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    (real_dir / "item").write_text("inside")
    alias = tmp_path / "alias_real"
    alias.symlink_to(real_dir)
    for src in (real_dir / "item", alias / "item"):
        with pytest.raises(ValueError, match="overlaps source"):
            move_file(src, real_dir, backup_suffix=".bak")
        assert (real_dir / "item").read_text() == "inside"
        assert not os.path.lexists(tmp_path / "real_dir.bak")


@pytest.mark.parametrize("kind", ["file", "dir"])
@pytest.mark.parametrize("cross_device", [False, True])
def test_move_file_restore_backup_when_dest_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, cross_device: bool
):
    dest = tmp_path / "config.json"
    bak = tmp_path / "config.json.bak"
    _make_entry(bak, kind, "restored-data")

    if cross_device:
        real_rename = os.rename
        if os.name == "posix":
            monkeypatch.setattr(
                ctypes,
                "CDLL",
                _make_fake_noreplace_cdll(
                    lambda s, d: errno.EXDEV if s == bak and d == dest else None
                ),
            )
        else:

            def exdev_rename(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
                if Path(s) == bak and Path(d) == dest:
                    raise OSError(errno.EXDEV, "Cross-device link")
                real_rename(s, d)

            monkeypatch.setattr(os, "rename", exdev_rename)

    move_file(bak, dest, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert not os.path.lexists(bak)
    _assert_entry(dest, kind, "restored-data")
    assert not list(tmp_path.glob("*.partial"))

    # If a concurrent writer creates dest before restore publishes, fail with FileExistsError
    # rather than rotating the concurrent dest over the source backup.
    if kind == "file" and not cross_device:
        dest2 = tmp_path / "config2.json"
        bak2 = tmp_path / "config2.json.bak"
        bak2.write_text("backup-source")
        real_mkdir = Path.mkdir
        raced = False

        def spawn_dest(self: Path, *args: Any, **kwargs: Any) -> None:
            nonlocal raced
            real_mkdir(self, *args, **kwargs)
            if not raced and self == dest2.parent:
                raced = True
                dest2.write_text("concurrent-dest")

        monkeypatch.setattr(Path, "mkdir", spawn_dest)
        with pytest.raises(FileExistsError):
            move_file(bak2, dest2, keep_backup=True, backup_suffix=".bak")
        monkeypatch.undo()

        assert raced
        assert bak2.read_text() == "backup-source"
        assert dest2.read_text() == "concurrent-dest"


def test_max_component_in_moved_tree_and_long_dest_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    if not hasattr(os, "pathconf"):
        pytest.skip("POSIX PC_NAME_MAX semantics")

    name_max = os.pathconf(tmp_path, "PC_NAME_MAX")
    assert name_max > 30

    # D3: Valid PC_NAME_MAX child in a cross-device moved tree succeeds and cleans up src.
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    max_child = "a" * name_max
    (src / max_child).write_text("data")
    real_replace = os.replace

    def exdev(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src and Path(d) == dst:
            raise OSError(errno.EXDEV, "simulate another volume")
        real_replace(s, d)

    monkeypatch.setattr(os, "replace", exdev)
    move_file(src, dst)
    monkeypatch.undo()
    assert not src.exists()
    assert (dst / max_child).read_text() == "data"
    assert not list(tmp_path.glob("*.partial"))

    # Long destination name (name_max - 4 bytes) replaced with pre-existing .bak backup (name_max bytes).
    long_dest = tmp_path / ("b" * (name_max - 4))
    long_bak = tmp_path / (long_dest.name + ".bak")
    long_dest.write_text("v1")
    long_bak.write_text("v0")

    atomic_write_text(long_dest, "v2", backup_suffix=".bak")
    assert long_dest.read_text() == "v2"
    assert long_bak.read_text() == "v1"

    long_src = tmp_path / "incoming.txt"
    long_src.write_text("v3")
    move_file(long_src, long_dest, keep_backup=True, backup_suffix=".bak")
    assert not long_src.exists()
    assert long_dest.read_text() == "v3"
    assert long_bak.read_text() == "v2"

    # Multi-byte UTF-8 long destination name truncates safely without splitting UTF-8 code points.
    utf8_chars = (name_max - 4) // 2
    utf8_dest = tmp_path / ("é" * utf8_chars)
    utf8_bak = tmp_path / (utf8_dest.name + ".bak")
    utf8_dest.write_text("u1")
    utf8_bak.write_text("u0")
    atomic_write_text(utf8_dest, "u2", backup_suffix=".bak")
    assert utf8_dest.read_text() == "u2"
    assert utf8_bak.read_text() == "u1"
    assert not list(tmp_path.glob(".*.old"))
    assert not list(tmp_path.glob("*.partial"))


@pytest.mark.parametrize("blocked", [["ctypes"], ["fcntl"], ["ctypes", "fcntl"]])
def test_import_and_core_ops_without_ctypes_or_fcntl(tmp_path: Path, blocked: list[str]):
    script = (
        "import sys\n"
        f"for mod in {blocked!r}:\n"
        "    sys.modules[mod] = None\n"
        "from pathlib import Path\n"
        "import strif\n"
        "assert strif.clean_alphanum('a b') == 'a_b'\n"
        f"root = Path({str(tmp_path)!r})\n"
        "f_src, f_dst = root / 'f_src.txt', root / 'f_dst.txt'\n"
        "f_src.write_text('ok')\n"
        "strif.move_file(f_src, f_dst, keep_backup=False)\n"
        "assert f_dst.read_text() == 'ok' and not f_src.exists()\n"
        "d_src, d_dst = root / 'd_src', root / 'd_dst'\n"
        "d_src.mkdir()\n"
        "(d_src / 'x.txt').write_text('dir-ok')\n"
        "strif.move_file(d_src, d_dst, keep_backup=False)\n"
        "assert (d_dst / 'x.txt').read_text() == 'dir-ok' and not d_src.exists()\n"
        "with strif.temp_output_file(dir=root) as (fd, p):\n"
        "    assert p.exists()\n"
        "assert not p.exists()\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_no_clobber_directory_fallback_and_missing_os_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    if os.name != "posix":
        pytest.skip("POSIX portable directory no-clobber fallback")

    # Simulate a POSIX platform without renameat2/renameatx_np (e.g. FreeBSD/musl/NFS/Pyodide).
    monkeypatch.setattr(sys, "platform", "freebsd14")

    # 1. Same-device directory move with keep_backup=False succeeds via mkdir+rename fallback.
    src_dir = tmp_path / "src_dir"
    dst_dir = tmp_path / "dst_dir"
    _make_entry(src_dir, "dir", "portable-dir")
    move_file(src_dir, dst_dir, keep_backup=False)
    assert not src_dir.exists()
    _assert_entry(dst_dir, "dir", "portable-dir")

    # 2. Existing empty destination directory is never clobbered.
    src_dir2 = tmp_path / "src_dir2"
    existing_empty = tmp_path / "existing_empty"
    _make_entry(src_dir2, "dir", "keep-me")
    existing_empty.mkdir()
    with pytest.raises(FileExistsError):
        move_file(src_dir2, existing_empty, keep_backup=False)
    _assert_entry(src_dir2, "dir", "keep-me")
    assert existing_empty.is_dir() and not list(existing_empty.iterdir())

    # 3. Racer writing into the reserved mkdir before os.rename raises FileExistsError and survives.
    raced_dst = tmp_path / "raced_dst"
    real_rename = os.rename

    def populate_reserved_dir(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src_dir2 and Path(d) == raced_dst:
            (raced_dst / "racer.txt").write_text("racer-kept")
        real_rename(s, d)

    monkeypatch.setattr(os, "rename", populate_reserved_dir)
    with pytest.raises(FileExistsError):
        move_file(src_dir2, raced_dst, keep_backup=False)
    monkeypatch.undo()
    monkeypatch.setattr(sys, "platform", "freebsd14")
    _assert_entry(src_dir2, "dir", "keep-me")
    assert (raced_dst / "racer.txt").read_text() == "racer-kept"

    # 4. Cross-device (EXDEV) directory move with keep_backup=False succeeds via fallback.
    exdev_dst = tmp_path / "exdev_dst"

    def exdev_on_first_rename(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src_dir2 and Path(d) == exdev_dst:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_rename(s, d)

    monkeypatch.setattr(os, "rename", exdev_on_first_rename)
    move_file(src_dir2, exdev_dst, keep_backup=False)
    monkeypatch.undo()
    monkeypatch.setattr(sys, "platform", "freebsd14")
    assert not src_dir2.exists()
    _assert_entry(exdev_dst, "dir", "keep-me")
    assert not list(tmp_path.glob("*.partial"))

    # 5. Directory rollback (copytree_atomic and move_file with backup) restores live dir on EIO.
    new_dir = tmp_path / "new_dir"
    live_dir = tmp_path / "live_dir"
    bak_dir = tmp_path / "live_dir.bak"
    _make_entry(new_dir, "dir", "incoming")
    _make_entry(live_dir, "dir", "live")
    _make_entry(bak_dir, "dir", "prior")
    real_path_replace = Path.replace

    def fail_live_commit(self: Path, target: Path) -> Path:
        if target == live_dir:
            raise OSError(errno.EIO, "commit EIO")
        return real_path_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_live_commit)
    with pytest.raises(OSError) as exc1:
        copytree_atomic(new_dir, live_dir, force=True)
    assert exc1.value.errno == errno.EIO
    _assert_entry(live_dir, "dir", "live")

    with pytest.raises(OSError) as exc2:
        move_file(new_dir, live_dir, keep_backup=True, backup_suffix=".bak")
    assert exc2.value.errno == errno.EIO
    _assert_entry(new_dir, "dir", "incoming")
    _assert_entry(live_dir, "dir", "live")
    _assert_entry(bak_dir, "dir", "prior")
    assert not list(tmp_path.glob(".*.old"))
    monkeypatch.undo()

    # 6. Missing os.link (e.g. Emscripten/Pyodide) raises OSError(ENOTSUP), never AttributeError.
    monkeypatch.setattr(sys, "platform", "freebsd14")
    monkeypatch.delattr(os, "link", raising=False)
    f_src, f_dst = tmp_path / "no_link_src.txt", tmp_path / "no_link_dst.txt"
    f_src.write_text("file-data")
    with pytest.raises(OSError) as exc_nolink:
        move_file(f_src, f_dst, keep_backup=False)
    monkeypatch.undo()
    assert exc_nolink.value.errno == errno.ENOTSUP
    assert f_src.read_text() == "file-data"
    assert not f_dst.exists()


def test_copy_to_backup_preserves_file_mode_mtime_and_xattrs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    if os.name != "posix":
        pytest.skip("POSIX permission and xattr semantics")

    # G5: copy_to_backup() preserves unmasked file mode and timestamps even under restrictive umask.
    src = tmp_path / "data.txt"
    src.write_text("important")
    target_ns = 1_700_000_000_222_333_444
    os.utime(src, ns=(target_ns, target_ns))
    os.chmod(src, 0o664)

    has_xattr = False
    setxattr: Any = getattr(os, "setxattr", None)
    getxattr: Any = getattr(os, "getxattr", None)
    if setxattr is not None and getxattr is not None:
        try:
            setxattr(src, "user.strif_backup", b"keep-me")
            has_xattr = True
        except OSError as e:
            if e.errno not in (errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)):
                raise

    old_umask = os.umask(0o077)
    try:
        bak = copy_to_backup(src, backup_suffix=".bak")
        assert bak is not None
        assert bak.read_text() == "important"
        assert stat.S_IMODE(bak.stat().st_mode) == 0o664
        assert bak.stat().st_mtime_ns == src.stat().st_mtime_ns
        if has_xattr and getxattr is not None:
            assert getxattr(bak, "user.strif_backup") == b"keep-me"
    finally:
        os.umask(old_umask)

    # Portable unit check for _copy_xattrs ordering (user.* before system.posix_acl_*) and errnos.
    # Deliberate internal check for platforms without os.listxattr (macOS/Windows).
    import strif.strif as strif_mod

    written: list[tuple[str, bytes]] = []

    def fake_listxattr(_p: Any, **_kw: Any) -> list[str]:
        return ["system.posix_acl_access", "user.alpha", "security.selinux", "user.beta"]

    def fake_getxattr(_p: Any, name: str, **_kw: Any) -> bytes:
        return f"val:{name}".encode()

    def fake_setxattr(_p: Any, name: str, val: bytes, **_kw: Any) -> None:
        if name == "security.selinux":
            raise PermissionError(errno.EPERM, "cannot set security xattr")
        written.append((name, val))

    monkeypatch.setattr(os, "listxattr", fake_listxattr, raising=False)
    monkeypatch.setattr(os, "getxattr", fake_getxattr, raising=False)
    monkeypatch.setattr(os, "setxattr", fake_setxattr, raising=False)
    strif_mod._copy_xattrs(src, tmp_path / "dummy")  # pyright: ignore[reportPrivateUsage]
    assert [name for name, _ in written] == ["user.alpha", "user.beta", "system.posix_acl_access"]

    # ENOTSUP from listxattr is ignored; non-ignored EIO from setxattr propagates.
    def list_enotsup(_p: Any, **_kw: Any) -> list[str]:
        raise OSError(errno.ENOTSUP, "unsupported")

    monkeypatch.setattr(os, "listxattr", list_enotsup, raising=False)
    strif_mod._copy_xattrs(src, tmp_path / "dummy")  # pyright: ignore[reportPrivateUsage]

    def set_eio(_p: Any, _name: str, _val: bytes, **_kw: Any) -> None:
        raise OSError(errno.EIO, "xattr io error")

    monkeypatch.setattr(os, "listxattr", fake_listxattr, raising=False)
    monkeypatch.setattr(os, "setxattr", set_eio, raising=False)
    with pytest.raises(OSError) as xattr_err:
        strif_mod._copy_xattrs(src, tmp_path / "dummy")  # pyright: ignore[reportPrivateUsage]
    monkeypatch.undo()
    assert xattr_err.value.errno == errno.EIO

    # copyfile_atomic on a directory fails fast with IsADirectoryError without leaving .partial.
    a_dir = tmp_path / "a_dir"
    a_dir.mkdir()
    with pytest.raises(IsADirectoryError):
        copyfile_atomic(a_dir, tmp_path / "not_a_file")
    assert not list(tmp_path.glob("not_a_file*.partial"))


def test_exdev_move_and_copyfile_preserve_xattrs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    setxattr: Any = getattr(os, "setxattr", None)
    getxattr: Any = getattr(os, "getxattr", None)
    if setxattr is None or getxattr is None:
        pytest.skip("os.setxattr/os.getxattr unavailable on this platform")

    probe = tmp_path / "probe.txt"
    probe.write_text("probe")
    try:
        setxattr(probe, "user.strif_probe", b"1")
    except OSError as e:
        if e.errno in (
            errno.ENOTSUP,
            getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
            getattr(errno, "ENOSYS", errno.ENOTSUP),
        ):
            pytest.skip(f"Filesystem does not support user.* xattrs: {e}")
        raise

    # Read-only 0o400 file preserves user.* xattr across copyfile_atomic(preserve_mode=True) and EXDEV move.
    ro_src = tmp_path / "ro_xattr.txt"
    ro_src.write_text("secret-ro")
    setxattr(ro_src, "user.strif_tag", b"ro-value")
    os.chmod(ro_src, 0o400)

    ro_copy = tmp_path / "ro_copy.txt"
    copyfile_atomic(ro_src, ro_copy, preserve_mode=True)
    assert getxattr(ro_copy, "user.strif_tag") == b"ro-value"
    assert stat.S_IMODE(ro_copy.stat().st_mode) == 0o400

    real_replace = os.replace
    ro_dst = tmp_path / "ro_moved.txt"

    def exdev_file(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == ro_src and Path(d) == ro_dst:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    monkeypatch.setattr(os, "replace", exdev_file)
    move_file(ro_src, ro_dst)
    monkeypatch.undo()
    assert not ro_src.exists()
    assert ro_dst.read_text() == "secret-ro"
    assert stat.S_IMODE(ro_dst.stat().st_mode) == 0o400
    assert getxattr(ro_dst, "user.strif_tag") == b"ro-value"

    # Directory tree with user.* xattrs on directory and read-only child survives EXDEV move.
    tree_src = tmp_path / "tree_xattr_src"
    tree_dst = tmp_path / "tree_xattr_dst"
    tree_src.mkdir()
    child = tree_src / "child.txt"
    child.write_text("child-data")
    setxattr(child, "user.strif_child", b"c1")
    os.chmod(child, 0o400)
    setxattr(tree_src, "user.strif_dir", b"d1")

    def exdev_dir(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == tree_src and Path(d) == tree_dst:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    monkeypatch.setattr(os, "replace", exdev_dir)
    move_file(tree_src, tree_dst)
    monkeypatch.undo()
    assert not tree_src.exists()
    assert getxattr(tree_dst, "user.strif_dir") == b"d1"
    assert getxattr(tree_dst / "child.txt", "user.strif_child") == b"c1"
    assert stat.S_IMODE((tree_dst / "child.txt").stat().st_mode) == 0o400


@pytest.mark.skipif(sys.platform != "win32", reason="Windows directory junctions")
def test_windows_junction_cross_volume_move_and_rmtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import importlib

    winapi: Any = importlib.import_module("_winapi")
    external = tmp_path / "external_target"
    external.mkdir()
    (external / "precious.txt").write_text("must-survive")

    src_dir = tmp_path / "tree_with_junction"
    dst_dir = tmp_path / "moved_tree"
    src_dir.mkdir()
    (src_dir / "local.txt").write_text("local")
    junc = src_dir / "junc"
    winapi.CreateJunction(str(external), str(junc))

    real_replace = os.replace

    def exdev_replace(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == src_dir and Path(d) == dst_dir:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    monkeypatch.setattr(os, "replace", exdev_replace)
    move_file(src_dir, dst_dir, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert not src_dir.exists()
    assert (dst_dir / "local.txt").read_text() == "local"
    assert (external / "precious.txt").read_text() == "must-survive"
    assert (dst_dir / "junc" / "precious.txt").read_text() == "must-survive"

    # Top-level junction cross-volume move and rmtree_or_file never touch external target.
    top_junc = tmp_path / "top_junc"
    moved_junc = tmp_path / "moved_junc"
    winapi.CreateJunction(str(external), str(top_junc))

    def exdev_top(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
        if Path(s) == top_junc and Path(d) == moved_junc:
            raise OSError(errno.EXDEV, "Cross-device link")
        real_replace(s, d)

    monkeypatch.setattr(os, "replace", exdev_top)
    move_file(top_junc, moved_junc, keep_backup=True, backup_suffix=".bak")
    monkeypatch.undo()

    assert not os.path.lexists(top_junc)
    assert (external / "precious.txt").read_text() == "must-survive"
    rmtree_or_file(moved_junc)
    assert not os.path.lexists(moved_junc)
    assert (external / "precious.txt").read_text() == "must-survive"


@pytest.mark.parametrize("prior_kind", ["file", "dir"])
def test_post_commit_displaced_cleanup_failure_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prior_kind: str
):
    dest = tmp_path / "live.txt"
    bak = tmp_path / "live.txt.bak"
    dest.write_text("v1")
    _make_entry(bak, prior_kind, "v0")

    real_unlink = os.unlink
    real_rmtree: Any = shutil.rmtree

    def fail_old_unlink(p: str | os.PathLike[str], *args: Any, **kwargs: Any) -> None:
        if Path(p).name.endswith(".old"):
            raise PermissionError(errno.EACCES, "cannot delete displaced file", str(p))
        real_unlink(p, *args, **kwargs)

    def fail_old_rmtree(p: str | os.PathLike[str], *args: Any, **kwargs: Any) -> None:
        if Path(p).name.endswith(".old"):
            raise PermissionError(errno.EACCES, "cannot delete displaced dir", str(p))
        real_rmtree(p, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", fail_old_unlink)
    monkeypatch.setattr(shutil, "rmtree", fail_old_rmtree)
    with pytest.warns(RuntimeWarning, match=r"Failed to clean up displaced path.*\.old"):
        atomic_write_text(dest, "v2", backup_suffix=".bak")
    monkeypatch.undo()

    assert dest.read_text() == "v2"
    assert bak.read_text() == "v1"
    leftovers = list(tmp_path.glob(".*.old"))
    assert len(leftovers) == 1
    rmtree_or_file(leftovers[0])


def test_clean_alphanum_ascii_only():
    # E14: re.ASCII prevents non-ASCII Unicode case-fold letters (Kelvin K, long s, Turkish I/i).
    assert clean_alphanum("\u212a\u017f\u0130\u0131") == "_"
    assert clean_alphanum("a\u212ab\u017fc") == "a_b_c"


@pytest.mark.parametrize("src_kind", ["file", "dir", "symlink"])
@pytest.mark.parametrize("dest_kind", ["absent", "file", "dir"])
@pytest.mark.parametrize("keep_backup", [True, False])
@pytest.mark.parametrize("cross_device", [False, True])
def test_move_file_success_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    src_kind: str,
    dest_kind: str,
    keep_backup: bool,
    cross_device: bool,
):
    if src_kind == "symlink" and os.name != "posix":
        pytest.skip("POSIX symlink semantics")

    src = tmp_path / "src_entry"
    dest = tmp_path / "dest_entry"
    bak = tmp_path / "dest_entry.bak"
    target_ns = 1_700_000_000_555_666_777
    expected_mtime_ns: int | None = None

    if src_kind == "file":
        src.write_text("new-file")
        if os.name == "posix":
            os.chmod(src, 0o640)
        os.utime(src, ns=(target_ns, target_ns))
        expected_mtime_ns = src.stat().st_mtime_ns
    elif src_kind == "dir":
        src.mkdir()
        (src / "marker.txt").write_text("new-dir")
        (src / "sub").mkdir()
        (src / "sub" / "nested.txt").write_text("nested")
        if os.name == "posix":
            (src / "inner_link").symlink_to("marker.txt")
    else:
        src.symlink_to("dangling_target")

    if dest_kind != "absent":
        _make_entry(dest, dest_kind, "old-dest")

    if cross_device:
        real_replace = os.replace
        real_rename = os.rename

        def exdev_replace(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            if Path(s) == src and Path(d) == dest:
                raise OSError(errno.EXDEV, "Cross-device link")
            real_replace(s, d)

        def exdev_rename(s: str | os.PathLike[str], d: str | os.PathLike[str]) -> None:
            if Path(s) == src and Path(d) == dest:
                raise OSError(errno.EXDEV, "Cross-device link")
            real_rename(s, d)

        monkeypatch.setattr(os, "replace", exdev_replace)
        if os.name == "posix":
            monkeypatch.setattr(
                ctypes,
                "CDLL",
                _make_fake_noreplace_cdll(
                    lambda s, d: errno.EXDEV if s == src and d == dest else None
                ),
            )
        else:
            monkeypatch.setattr(os, "rename", exdev_rename)

    if dest_kind != "absent" and not keep_backup:
        with pytest.raises(FileExistsError):
            move_file(src, dest, keep_backup=False, backup_suffix=".bak")
        monkeypatch.undo()
        assert os.path.lexists(src)
        _assert_entry(dest, dest_kind, "old-dest")
        assert not os.path.lexists(bak)
    else:
        move_file(src, dest, keep_backup=keep_backup, backup_suffix=".bak")
        monkeypatch.undo()
        assert not os.path.lexists(src)
        if src_kind == "file":
            assert dest.is_file() and not dest.is_symlink()
            assert dest.read_text() == "new-file"
            assert dest.stat().st_mtime_ns == expected_mtime_ns
            if os.name == "posix":
                assert stat.S_IMODE(dest.stat().st_mode) == 0o640
        elif src_kind == "dir":
            _assert_entry(dest, "dir", "new-dir")
            assert (dest / "sub" / "nested.txt").read_text() == "nested"
            if os.name == "posix":
                assert (dest / "inner_link").is_symlink()
                assert os.readlink(dest / "inner_link") == "marker.txt"
        else:
            assert dest.is_symlink()
            assert os.readlink(dest) == "dangling_target"

        if dest_kind != "absent" and keep_backup:
            _assert_entry(bak, dest_kind, "old-dest")
        else:
            assert not os.path.lexists(bak)

    assert not list(tmp_path.glob(".*.old"))
    assert not list(tmp_path.glob("*.partial"))
