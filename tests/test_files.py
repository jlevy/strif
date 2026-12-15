import contextlib
import ctypes
import errno
import importlib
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

PathArg = str | os.PathLike[str]


def _make_entry(path: Path, kind: str, content: str) -> Path:
    if kind == "file":
        path.write_text(content)
    elif kind == "dir":
        path.mkdir()
        (path / "marker.txt").write_text(content)
    else:
        path.symlink_to(content)
    return path


def _assert_entry(path: Path | None, kind: str, content: str) -> None:
    assert path is not None
    if kind == "file":
        assert path.is_file() and not path.is_symlink() and path.read_text() == content
    elif kind == "dir":
        assert path.is_dir() and not path.is_symlink()
        assert (path / "marker.txt").read_text() == content
    else:
        assert path.is_symlink() and os.readlink(path) == content


def _assert_clean_dir(directory: Path) -> None:
    assert not list(directory.glob(".*.old")) and not list(directory.glob("*.partial"))


def _raiser(exc: BaseException) -> Callable[..., Any]:
    def _fn(*_a: object, **_kw: object) -> Any:
        raise exc

    return _fn


def _make_fake_noreplace_cdll(hook: Callable[[Path, Path], int | None]) -> Any:
    """Fake `ctypes.CDLL` whose `renameatx_np`/`renameat2` calls `hook(src, dst)`."""
    real_libc = ctypes.CDLL(None, use_errno=True)
    real_fn: Any = getattr(
        real_libc, "renameatx_np" if sys.platform == "darwin" else "renameat2", None
    )

    class _FakeFn:
        argtypes: list[Any] = []
        restype: Any = None

        def __call__(self, sdfd: int, sb: bytes, ddfd: int, db: bytes, flags: int) -> int:
            err = hook(Path(os.fsdecode(sb)), Path(os.fsdecode(db)))
            if err is not None or real_fn is None:
                ctypes.set_errno(err if err is not None else errno.ENOTSUP)
                return -1
            real_fn.argtypes, real_fn.restype = self.argtypes, self.restype
            return int(real_fn(sdfd, sb, ddfd, db, flags))

    class _FakeLibc:
        renameatx_np: _FakeFn = _FakeFn()
        renameat2: _FakeFn = _FakeFn()

    def _factory(*_a: object, **_kw: object) -> _FakeLibc:
        return _FakeLibc()

    return _factory


def _force_exdev(
    mp: pytest.MonkeyPatch,
    src: Path,
    dst: Path,
    *,
    include_noreplace: bool = False,
    include_rename: bool = False,
    include_link: bool = False,
) -> None:
    """Raise `EXDEV` when `os.replace` (and optional sibling ops) targets `(src, dst)`."""

    def _wrap(real_fn: Any) -> Any:
        def _fn(s: PathArg, d: PathArg, *a: Any, **kw: Any) -> Any:
            if (Path(s), Path(d)) == (src, dst):
                raise OSError(errno.EXDEV, "Cross-device link")
            return real_fn(s, d, *a, **kw)

        return _fn

    mp.setattr(os, "replace", _wrap(os.replace))
    if include_rename or (include_noreplace and os.name != "posix"):
        mp.setattr(os, "rename", _wrap(os.rename))
    if include_noreplace and os.name == "posix":
        cdll = _make_fake_noreplace_cdll(lambda s, d: errno.EXDEV if (s, d) == (src, dst) else None)
        mp.setattr(ctypes, "CDLL", cdll)
    if include_link:
        mp.setattr(os, "link", _wrap(os.link))


def _disable_native_noreplace(mp: pytest.MonkeyPatch) -> None:
    """Force `_rename_noreplace_posix` to raise `ENOTSUP` as on platforms without renameat2."""
    mp.setattr(sys, "platform", "freebsd14")


def _fail_path_replace(
    mp: pytest.MonkeyPatch,
    err: BaseException,
    *,
    target: Path | None = None,
    exclude_src: Path | None = None,
) -> list[tuple[Path, Path]]:
    real_replace, hits = Path.replace, list[tuple[Path, Path]]()

    def _wrapped(self: Path, dst: Path) -> Path:
        if (target is None or dst == target) and (exclude_src is None or self != exclude_src):
            hits.append((self, dst))
            raise err
        return real_replace(self, dst)

    mp.setattr(Path, "replace", _wrapped)
    return hits


def _hook_os_replace(
    mp: pytest.MonkeyPatch,
    *,
    before: Callable[[Path, Path], None] | None = None,
    after: Callable[[Path, Path], None] | None = None,
) -> None:
    real_replace = os.replace

    def _wrapped(s: PathArg, d: PathArg) -> None:
        sp, dp = Path(s), Path(d)
        if before is not None:
            before(sp, dp)
        real_replace(s, d)
        if after is not None:
            after(sp, dp)

    mp.setattr(os, "replace", _wrapped)


def _hook_copy(mp: pytest.MonkeyPatch, callback: Callable[[], None]) -> None:
    def _wrap(real_fn: Any) -> Any:
        def _fn(*a: Any, **kw: Any) -> Any:
            callback()
            return real_fn(*a, **kw)

        return _fn

    mp.setattr(shutil, "copyfile", _wrap(shutil.copyfile))
    mp.setattr(shutil, "copyfileobj", _wrap(shutil.copyfileobj))


def _race_on_mkdir(mp: pytest.MonkeyPatch, parent: Path, action: Callable[[], Any]) -> list[bool]:
    real_mkdir, raced = Path.mkdir, list[bool]()

    def _wrapped(self: Path, *a: Any, **kw: Any) -> None:
        real_mkdir(self, *a, **kw)
        if not raced and self == parent:
            raced.append(True)
            action()

    mp.setattr(Path, "mkdir", _wrapped)
    return raced


# ---- Atomic writes & parent directories ----


def test_atomic_output_file_core_backups_dirs_and_symlinks(tmp_path: Path):
    target = tmp_path / "a" / "b" / "file.txt"
    assert make_parent_dirs(str(target)) == target and target.parent.is_dir()
    out = tmp_path / "sub" / "nested" / "out.txt"
    with atomic_output_file(out, make_parents=True) as tmp:
        tmp.write_text("v1")
    with atomic_output_file(out, backup_suffix=".bak") as tmp:
        tmp.write_text("v2")
    assert out.read_text() == "v2" and (out.parent / "out.txt.bak").read_text() == "v1"
    for content in ("v3", "v4"):
        with atomic_output_file(out, backup_suffix="{timestamp}.bak") as tmp:
            tmp.write_text(content)
    ts_baks = sorted(p.read_text() for p in out.parent.glob("out.txt?*.bak"))
    assert out.read_text() == "v4" and ts_baks == ["v2", "v3"]
    _assert_clean_dir(out.parent)

    dir_target = _make_entry(tmp_path / "dir_target", "dir", "child")
    with pytest.raises(FileExistsError), atomic_output_file(dir_target) as tmp:
        tmp.write_text("x")
    with atomic_output_file(dir_target, force=True) as tmp:
        tmp.write_text("now a file")
    _assert_entry(dir_target, "file", "now a file")
    with pytest.raises(FileExistsError), atomic_output_file(dir_target, force=False) as tmp:
        _make_entry(tmp, "dir", "x")
    with atomic_output_file(dir_target, force=True) as tmp:
        _make_entry(tmp, "dir", "dir again")
    _assert_entry(dir_target, "dir", "dir again")
    _assert_clean_dir(tmp_path)
    if os.name == "posix":
        real_dir = _make_entry(tmp_path / "real_dir", "dir", "safe")
        link_to_dir = _make_entry(tmp_path / "link_to_dir", "symlink", str(real_dir))
        atomic_write_text(link_to_dir, "regular file")
        _assert_entry(link_to_dir, "file", "regular file")
        _assert_entry(real_dir, "dir", "safe")
        with atomic_output_file(tmp_path / "dangling_dest") as tmp:
            tmp.symlink_to("nonexistent_target")
        _assert_entry(tmp_path / "dangling_dest", "symlink", "nonexistent_target")


def test_atomic_output_file_failure_injection_and_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    existing = _make_entry(tmp_path / "existing.txt", "file", "original")
    with pytest.raises(RuntimeError), atomic_output_file(existing) as staged:
        staged.write_text("partial")
        raise RuntimeError("boom")
    assert existing.read_text() == "original" and staged.exists()
    with pytest.raises(OSError, match="target file missing"), atomic_output_file(tmp_path / "none"):
        pass

    prior_bak = _make_entry(tmp_path / "existing.txt.bak", "file", "older")
    dir_dest = _make_entry(tmp_path / "keep_dir", "dir", "intact")
    for dest, suffix, force, target_filter in (
        (existing, None, False, None),
        (existing, ".bak", False, existing),
        (dir_dest, None, True, None),
    ):
        with monkeypatch.context() as mp:
            _fail_path_replace(mp, OSError(errno.EIO, "simulated commit"), target=target_filter)
            with (
                pytest.raises(OSError, match="simulated commit"),
                atomic_output_file(dest, backup_suffix=suffix, force=force) as failed_tmp,
            ):
                failed_tmp.write_text("uncommitted")
        assert not failed_tmp.exists()
    assert existing.read_text() == "original" and prior_bak.read_text() == "older"
    _assert_entry(dir_dest, "dir", "intact")
    assert not list(tmp_path.glob(".*.old"))
    for bad_d, bad_s in ((tmp_path / "..", None), (tmp_path / "f", "/bad"), (tmp_path / "f", "")):
        with pytest.raises(ValueError), atomic_output_file(bad_d, backup_suffix=bad_s):
            pass


def test_atomic_write_text_bytes_mode_and_devnull(tmp_path: Path):
    nested = tmp_path / "sub" / "a.txt"
    atomic_write_text(nested, "café", make_parents=True, encoding="latin-1")
    atomic_write_text(nested, "second", backup_suffix=".bak")
    assert nested.read_text() == "second"
    assert (tmp_path / "sub" / "a.txt.bak").read_bytes() == "café".encode("latin-1")

    bytes_path = tmp_path / "b.bin"
    atomic_write_bytes(bytes_path, b"\x00\x01\x02")
    assert bytes_path.read_bytes() == b"\x00\x01\x02"
    atomic_write_text(os.devnull, "discarded")
    atomic_write_bytes(os.devnull, b"discarded")

    s_txt, s_bin = tmp_path / "secret.txt", tmp_path / "secret.bin"
    atomic_write_text(s_txt, "top-secret", mode=0o600)
    atomic_write_bytes(s_bin, b"\x01\x02", mode=0o600)
    assert s_txt.read_text() == "top-secret" and s_bin.read_bytes() == b"\x01\x02"
    if os.name == "posix":
        assert stat.S_IMODE(s_txt.stat().st_mode) == stat.S_IMODE(s_bin.stat().st_mode) == 0o600
    keep = _make_entry(tmp_path / "keep.txt", "file", "unchanged")
    for mode in (None, 0o600):
        with pytest.raises(LookupError):
            atomic_write_text(keep, "t", encoding="bogus-encoding", mode=mode)
    assert keep.read_text() == "unchanged"


# ---- Temporary outputs, rmtree_or_file, chmod_native ----


def test_temp_output_file_and_dir_lifecycles_and_ofd_guard(tmp_path: Path):
    work_root = tmp_path / "nested_tmp"
    with temp_output_file(dir=work_root, make_parents=True) as (fd, path):
        assert path.parent == work_root and path.exists()
    with pytest.raises(OSError):
        os.fstat(fd)
    with temp_output_file() as (fd_manual, path_manual):
        os.close(fd_manual)
    with temp_output_dir(dir=work_root, make_parents=True) as d:
        (d / "a.txt").write_text("x")
    assert not path.exists() and not path_manual.exists() and not d.exists()

    for ac in (False, True):
        with pytest.raises(RuntimeError), temp_output_file(always_clean=ac) as (fd_e, p_e):
            raise RuntimeError("boom")
        with pytest.raises(OSError):
            os.fstat(fd_e)
        assert p_e.exists() is (not ac)
        rmtree_or_file(p_e, ignore_errors=True)
        with pytest.raises(RuntimeError), temp_output_dir(always_clean=ac) as d_e:
            raise RuntimeError("boom")
        assert d_e.is_dir() is (not ac)
        rmtree_or_file(d_e, ignore_errors=True)

    # Reusing a closed fd integer (different file, or same path via POSIX OFD check) never closes it.
    unrelated = _make_entry(tmp_path / "unrelated.txt", "file", "unrelated")
    cases: list[tuple[bool, bool, int]] = [(False, exc, os.O_RDONLY) for exc in (False, True)]
    fcntl_mod: Any = importlib.import_module("fcntl") if sys.platform != "win32" else None
    if fcntl_mod is not None:
        cases.extend((True, exc, fl) for exc in (False, True) for fl in (os.O_RDONLY, os.O_RDWR))
    for same_path, raise_exc, flags in cases:
        reopened = None
        ctx: Any = pytest.raises(RuntimeError) if raise_exc else contextlib.nullcontext()
        try:
            with ctx, temp_output_file(dir=tmp_path, always_clean=raise_exc) as (tfd, tpath):
                if same_path:
                    os.write(tfd, b"same-path-ofd")
                os.close(tfd)
                reopened = os.open(tpath if same_path else unrelated, flags)
                assert reopened == tfd
                fl_before = (
                    fcntl_mod.fcntl(reopened, fcntl_mod.F_GETFL)
                    if same_path and fcntl_mod
                    else None
                )
                if raise_exc:
                    raise RuntimeError("boom")
            assert reopened is not None
            assert os.read(reopened, 32) == (b"same-path-ofd" if same_path else b"unrelated")
            if fl_before is not None and fcntl_mod is not None:
                assert fcntl_mod.fcntl(reopened, fcntl_mod.F_GETFL) == fl_before
        finally:
            if reopened is not None:
                os.close(reopened)


def test_rmtree_or_file_and_chmod_native(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    f, d = _make_entry(tmp_path / "f.txt", "file", "x"), _make_entry(tmp_path / "dir", "dir", "y")
    rmtree_or_file(f)
    rmtree_or_file(d)
    assert not f.exists() and not d.exists()
    rmtree_or_file(tmp_path / "missing", ignore_errors=True)
    with pytest.raises(FileNotFoundError):
        rmtree_or_file(tmp_path / "missing", ignore_errors=False)

    locked = _make_entry(tmp_path / "locked.txt", "file", "x")
    with monkeypatch.context() as mp:
        mp.setattr(os, "unlink", _raiser(PermissionError("cannot unlink")))
        rmtree_or_file(locked, ignore_errors=True)
        with pytest.raises(PermissionError):
            rmtree_or_file(locked, ignore_errors=False)

    if os.name == "posix":
        real = _make_entry(tmp_path / "real", "dir", "safe")
        sym = _make_entry(tmp_path / "sym_dir", "symlink", str(real))
        broken = _make_entry(tmp_path / "broken_link", "symlink", str(tmp_path / "missing"))
        rmtree_or_file(sym)
        rmtree_or_file(broken, ignore_errors=True)
        assert not os.path.lexists(sym) and not os.path.lexists(broken)
        _assert_entry(real, "dir", "safe")

        dash = _make_entry(tmp_path / "-leading-dash.txt", "file", "hi")
        os.chmod(dash, 0o755)
        monkeypatch.chdir(tmp_path)
        chmod_native(Path("-leading-dash.txt"), "-x")
        assert stat.S_IMODE(dash.stat().st_mode) & 0o100 == 0
        chmod_native(Path("-leading-dash.txt"), "a-x")
        assert stat.S_IMODE(dash.stat().st_mode) == 0o644
        with pytest.raises(subprocess.CalledProcessError):
            chmod_native(Path("-leading-dash.txt"), "-N")
        sub = _make_entry(tmp_path / "rec", "dir", "data")
        os.chmod(sub / "marker.txt", 0o200)
        chmod_native(sub, "u+r", recursive=True)
        assert stat.S_IMODE((sub / "marker.txt").stat().st_mode) & 0o400 == 0o400

    monkeypatch.setattr(os, "name", "nt")
    with pytest.raises(NotImplementedError):
        chmod_native(tmp_path / "any.txt", "+x")


# ---- Atomic copies, backups, permissions, FIFOs, and xattrs ----


def test_copyfile_and_copytree_atomic(tmp_path: Path):
    src = _make_entry(tmp_path / "script.sh", "file", "#!/bin/sh\necho hi\n")
    if os.name == "posix":
        os.chmod(src, 0o755)
    os.utime(src, ns=(1_700_000_000_123_456_789, 1_700_000_000_123_456_789))
    dst, same_name_dst = tmp_path / "script_copy.sh", tmp_path / "sub" / "script.sh"
    copyfile_atomic(src, dst)
    copyfile_atomic(src, os.devnull)
    copyfile_atomic(src, same_name_dst, make_parents=True)
    assert dst.stat().st_mtime_ns == src.stat().st_mtime_ns
    assert file_mtime_hash(same_name_dst) == file_mtime_hash(src)
    if os.name == "posix":
        cur_umask = os.umask(0o022)
        os.umask(cur_umask)
        assert stat.S_IMODE(dst.stat().st_mode) == (0o755 & ~cur_umask)
    with pytest.raises(IsADirectoryError):
        copyfile_atomic(_make_entry(tmp_path / "a_dir", "dir", "x"), tmp_path / "not_a_file")
    copytree_atomic(src, tmp_path / "file_via_tree.sh")
    assert (tmp_path / "file_via_tree.sh").read_text() == src.read_text()
    dst_dir = tmp_path / "tree_dst"
    dst_dir.mkdir()
    (dst_dir / "old.txt").write_text("v1")
    copytree_atomic(_make_entry(tmp_path / "tree_src", "dir", "v2"), dst_dir, force=True)
    _assert_entry(dst_dir, "dir", "v2")
    assert not (dst_dir / "old.txt").exists()
    # H3: Snapshot destination inside source must not copy its own staging dir into the snapshot.
    snap_src = _make_entry(tmp_path / "snap_src", "dir", "item")
    copytree_atomic(snap_src, snap_src / "snapshot")
    assert sorted(
        p.relative_to(snap_src / "snapshot").as_posix() for p in (snap_src / "snapshot").rglob("*")
    ) == ["marker.txt"]
    assert (snap_src / "snapshot" / "marker.txt").read_text() == "item"
    if os.name == "posix":
        lsrc = _make_entry(tmp_path / "link_src", "symlink", "missing_target")
        copytree_atomic(lsrc, tmp_path / "link_dst", symlinks=True)
        _assert_entry(tmp_path / "link_dst", "symlink", "missing_target")
    _assert_clean_dir(tmp_path)


def test_copyfile_atomic_permissions_and_umask(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if os.name != "posix":
        pytest.skip("POSIX permission and umask semantics")

    pub = _make_entry(tmp_path / "pub.txt", "file", "hello")
    priv = _make_entry(tmp_path / "priv.txt", "file", "secret")
    ro = _make_entry(tmp_path / "ro.txt", "file", "readonly")
    os.utime(pub, ns=(1_700_000_000_222_333_444, 1_700_000_000_222_333_444))
    os.utime(ro, ns=(1_700_000_000_987_654_321, 1_700_000_000_987_654_321))
    for p, m in ((pub, 0o664), (priv, 0o600), (ro, 0o400)):
        os.chmod(p, m)
    old_umask = os.umask(0o077)
    try:
        masked, exact, ro_dst = tmp_path / "m.txt", tmp_path / "e.txt", tmp_path / "ro_copy.txt"
        copyfile_atomic(pub, masked)
        copyfile_atomic(pub, exact, preserve_mode=True)
        copyfile_atomic(ro, ro_dst)
        bak = copy_to_backup(pub, backup_suffix=".bak")  # G5: unmasked mode + mtime
        assert stat.S_IMODE(masked.stat().st_mode) == 0o600
        assert stat.S_IMODE(exact.stat().st_mode) == 0o664
        assert bak is not None and stat.S_IMODE(bak.stat().st_mode) == 0o664
        assert bak.stat().st_mtime_ns == pub.stat().st_mtime_ns
        assert ro_dst.read_text() == "readonly" and stat.S_IMODE(ro_dst.stat().st_mode) == 0o400
        assert ro_dst.stat().st_mtime_ns == ro.stat().st_mtime_ns
        os.umask(0o022)
        with monkeypatch.context() as mp:
            _hook_copy(mp, _raiser(RuntimeError("mid-copy failure")))
            with pytest.raises(RuntimeError, match="mid-copy failure"):
                copyfile_atomic(priv, tmp_path / "priv_dst.txt")
        partials = list(tmp_path.glob("priv_dst.txt*.partial"))
        assert len(partials) == 1 and stat.S_IMODE(partials[0].stat().st_mode) == 0o600
    finally:
        os.umask(old_umask)


def test_copyfile_atomic_rejects_fifo_without_blocking(tmp_path: Path):
    if os.name != "posix" or not hasattr(os, "mkfifo"):
        pytest.skip("POSIX FIFO semantics")

    fifo = tmp_path / "named_pipe"
    os.mkfifo(fifo)
    fifo_link = _make_entry(tmp_path / "pipe_link", "symlink", str(fifo))

    def _run(target_fn: Callable[[], Any], box: list[BaseException]) -> None:
        try:
            target_fn()
        except BaseException as exc:
            box.append(exc)

    for fn in (
        lambda: copyfile_atomic(fifo, tmp_path / "out1"),
        lambda: copyfile_atomic(fifo_link, tmp_path / "out2"),
        lambda: copytree_atomic(fifo, tmp_path / "out3"),
        lambda: copy_to_backup(fifo_link, backup_suffix=".bak"),
    ):
        caught: list[BaseException] = []
        worker = threading.Thread(target=_run, args=(fn, caught), daemon=True)
        worker.start()
        worker.join(timeout=2.0)
        assert not worker.is_alive() and len(caught) == 1
        assert isinstance(caught[0], shutil.SpecialFileError)
    _assert_clean_dir(tmp_path)


def test_backup_helpers_and_symlink_snapshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for helper in (move_to_backup, copy_to_backup):
        assert helper(tmp_path / "missing.txt") is None
        with pytest.raises(ValueError):
            helper(tmp_path / "missing.txt", backup_suffix="/bad")
    src = _make_entry(tmp_path / "data.txt", "file", "v1")
    assert move_to_backup(src, None) is None and copy_to_backup(src, None) is None
    bak = copy_to_backup(src, backup_suffix=".bak")
    assert bak == tmp_path / "data.txt.bak" and bak is not None and bak.read_text() == "v1"
    with monkeypatch.context() as mp:
        _hook_copy(mp, _raiser(PermissionError("simulated copy failure")))
        with pytest.raises(PermissionError):
            copy_to_backup(src, backup_suffix=".bak")
    assert bak.read_text() == "v1"

    src_dir = _make_entry(tmp_path / "mydir", "dir", "inside")
    _assert_entry(copy_to_backup(src_dir, backup_suffix=".copy"), "dir", "inside")
    old_file_bak = _make_entry(tmp_path / "mydir.bak", "file", "stale file")
    assert move_to_backup(src_dir, ".bak") == old_file_bak
    _assert_entry(old_file_bak, "dir", "inside")
    # H4: move_to_backup unlinks source when backup_path is already a hard link to the same inode.
    hl_src = _make_entry(tmp_path / "hl.txt", "file", "original")
    hl_bak = tmp_path / "hl.txt.bak"
    os.link(hl_src, hl_bak)
    assert move_to_backup(hl_src, ".bak") == hl_bak
    assert not hl_src.exists() and hl_bak.read_text() == "original"
    hl_src.write_text("rewritten")
    assert hl_bak.read_text() == "original"
    if os.name != "posix":
        return

    # symlinks=False snapshots targets independently; dangling raises unless symlinks=True.
    target = _make_entry(tmp_path / "target.txt", "file", "v1")
    sym_bak = copy_to_backup(_make_entry(tmp_path / "lnk", "symlink", str(target)), ".bak")
    target.unlink()
    _assert_entry(sym_bak, "file", "v1")
    ext_target, link_dir = _make_entry(tmp_path / "ext.txt", "file", "ext-v1"), tmp_path / "ldir"
    link_dir.mkdir()
    (link_dir / "ref.txt").symlink_to(ext_target)
    dir_bak = copy_to_backup(link_dir, backup_suffix=".bak")
    ext_target.unlink()
    assert dir_bak is not None
    _assert_entry(dir_bak / "ref.txt", "file", "ext-v1")
    dangling = _make_entry(tmp_path / "dangling", "symlink", "nonexistent_target")
    with pytest.raises(FileNotFoundError):
        copy_to_backup(dangling, backup_suffix=".bak")
    assert not os.path.lexists(tmp_path / "dangling.bak")
    _assert_entry(copy_to_backup(dangling, ".sym", symlinks=True), "symlink", "nonexistent_target")


def test_copy_xattrs_ordering_and_errnos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Implementation-level check: portable _copy_xattrs ordering (user.* before system.posix_acl_*)
    # and errno filtering on platforms without os.listxattr (macOS/Windows).
    import strif.strif as strif_mod

    src, dst = _make_entry(tmp_path / "src.txt", "file", "x"), tmp_path / "dst.txt"
    written: list[tuple[str, bytes]] = []
    names = ["system.posix_acl_access", "user.alpha", "security.selinux", "user.beta"]

    def fake_list(_p: Any, **_kw: Any) -> list[str]:
        return names

    def fake_get(_p: Any, name: str, **_kw: Any) -> bytes:
        return f"val:{name}".encode()

    def fake_set(_p: Any, name: str, val: bytes, **_kw: Any) -> None:
        if name == "security.selinux":
            raise PermissionError(errno.EPERM, "cannot set security xattr")
        written.append((name, val))

    with monkeypatch.context() as mp:
        mp.setattr(os, "listxattr", fake_list, raising=False)
        mp.setattr(os, "getxattr", fake_get, raising=False)
        mp.setattr(os, "setxattr", fake_set, raising=False)
        strif_mod._copy_xattrs(src, dst)  # pyright: ignore[reportPrivateUsage]
        assert [n for n, _ in written] == ["user.alpha", "user.beta", "system.posix_acl_access"]
        mp.setattr(os, "listxattr", _raiser(OSError(errno.ENOTSUP, "unsupported")), raising=False)
        strif_mod._copy_xattrs(src, dst)  # pyright: ignore[reportPrivateUsage]
        mp.setattr(os, "listxattr", fake_list, raising=False)
        mp.setattr(os, "setxattr", _raiser(OSError(errno.EIO, "xattr io error")), raising=False)
        with pytest.raises(OSError) as xattr_err:
            strif_mod._copy_xattrs(src, dst)  # pyright: ignore[reportPrivateUsage]
        assert xattr_err.value.errno == errno.EIO


def test_exdev_move_and_copy_preserve_real_xattrs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    setxattr: Any = getattr(os, "setxattr", None)
    getxattr: Any = getattr(os, "getxattr", None)
    if setxattr is None or getxattr is None:
        pytest.skip("os.setxattr/os.getxattr unavailable on this platform")
    try:
        setxattr(_make_entry(tmp_path / "probe.txt", "file", "p"), "user.strif_probe", b"1")
    except OSError as e:
        if e.errno in {errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", 0), getattr(errno, "ENOSYS", 0)}:
            pytest.skip(f"Filesystem does not support user.* xattrs: {e}")
        raise

    ro_src = _make_entry(tmp_path / "ro_xattr.txt", "file", "secret-ro")
    setxattr(ro_src, "user.strif_tag", b"ro-value")
    os.chmod(ro_src, 0o400)
    ro_bak = copy_to_backup(ro_src, backup_suffix=".bak")
    ro_copy, ro_dst = tmp_path / "ro_copy.txt", tmp_path / "ro_moved.txt"
    copyfile_atomic(ro_src, ro_copy, preserve_mode=True)
    with monkeypatch.context() as mp:
        _force_exdev(mp, ro_src, ro_dst)
        move_file(ro_src, ro_dst)
    assert not ro_src.exists() and ro_bak is not None
    for p in (ro_bak, ro_copy, ro_dst):
        assert getxattr(p, "user.strif_tag") == b"ro-value"
        assert stat.S_IMODE(p.stat().st_mode) == 0o400

    tree_src, tree_dst = _make_entry(tmp_path / "t_src", "dir", "child-data"), tmp_path / "t_dst"
    setxattr(tree_src / "marker.txt", "user.strif_child", b"c1")
    os.chmod(tree_src / "marker.txt", 0o400)
    setxattr(tree_src, "user.strif_dir", b"d1")
    with monkeypatch.context() as mp:
        _force_exdev(mp, tree_src, tree_dst)
        move_file(tree_src, tree_dst)
    assert not tree_src.exists() and getxattr(tree_dst, "user.strif_dir") == b"d1"
    assert getxattr(tree_dst / "marker.txt", "user.strif_child") == b"c1"
    assert stat.S_IMODE((tree_dst / "marker.txt").stat().st_mode) == 0o400


# ---- move_file core behavior, matrix, aliases, and platform edges ----


def test_move_file_edges_and_hardlink_aliases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dest = _make_entry(tmp_path / "important.txt", "file", "precious")
    with pytest.raises(FileNotFoundError):
        move_file(tmp_path / "missing.txt", dest, keep_backup=True)
    with pytest.raises(ValueError):
        move_file(dest, tmp_path / "..")
    assert dest.read_text() == "precious" and not list(tmp_path.glob("important.txt*.bak"))

    move_file(str(dest), str(dest), keep_backup=True)
    move_file(_make_entry(tmp_path / "case_name.txt", "file", "cased"), tmp_path / "CASE_NAME.txt")
    assert (tmp_path / "CASE_NAME.txt").read_text() == "cased"
    assert "CASE_NAME.txt" in {p.name for p in tmp_path.iterdir()}
    assert not list(tmp_path.glob("CASE_NAME.txt*.bak"))
    move_file(dest, tmp_path / "sub" / "moved.txt", keep_backup=False)
    assert (tmp_path / "sub" / "moved.txt").read_text() == "precious"

    # B3: Hard-linked target/backup, 2- & 3-way hard-linked src/dst, and ENOTSUP copy fallback.
    src = _make_entry(tmp_path / "src.txt", "file", "v2")
    target, bak = _make_entry(tmp_path / "t.txt", "file", "v1"), tmp_path / "t.txt.bak"
    os.link(target, bak)
    move_file(src, target, keep_backup=True, backup_suffix=".bak")
    assert not src.exists() and target.read_text() == "v2" and bak.read_text() == "v1"

    a, b, a2 = _make_entry(tmp_path / "a", "file", "shared"), tmp_path / "b", tmp_path / "a2"
    os.link(a, b)
    with pytest.raises(FileExistsError):
        move_file(a, b, keep_backup=False)
    move_file(a, b, keep_backup=True, backup_suffix=".bak")
    b_bak = tmp_path / "b.bak"
    assert not a.exists() and b.read_text() == "shared" and b_bak.read_text() == "shared"
    os.link(b, a2)
    assert os.path.samefile(a2, b) and os.path.samefile(b, b_bak)
    move_file(a2, b, keep_backup=True, backup_suffix=".bak")
    assert not a2.exists() and b.read_text() == "shared" and b_bak.read_text() == "shared"

    # I1: Distinct hard links differing only by case on a case-sensitive FS must not no-op.
    case_lo, case_hi = _make_entry(tmp_path / "report", "file", "v1"), tmp_path / "REPORT"
    if not case_hi.exists():  # case-sensitive filesystem (e.g. Linux ext4/tmpfs)
        os.link(case_lo, case_hi)
        with pytest.raises(FileExistsError):
            move_file(case_lo, case_hi, keep_backup=False)
        assert case_lo.exists() and case_hi.exists()
        move_file(case_lo, case_hi, keep_backup=True, backup_suffix=".bak")
        assert not case_lo.exists() and case_hi.read_text() == "v1"
        assert (tmp_path / "REPORT.bak").read_text() == "v1"

    c1, c2 = _make_entry(tmp_path / "c1", "file", "copied-bak"), tmp_path / "c2"
    os.link(c1, c2)
    with monkeypatch.context() as mp:
        mp.setattr(os, "link", _raiser(OSError(errno.ENOTSUP, "hardlinks unsupported")))
        move_file(c1, c2, keep_backup=True, backup_suffix=".bak")
    assert not c1.exists() and c2.read_text() == "copied-bak"
    assert (tmp_path / "c2.bak").read_text() == "copied-bak"
    _assert_clean_dir(tmp_path)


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

    src, dest, bak = tmp_path / "src_entry", tmp_path / "dest_entry", tmp_path / "dest_entry.bak"
    payload = "dangling_target" if src_kind == "symlink" else f"new-{src_kind}"
    _make_entry(src, src_kind, payload)
    expected_mtime_ns: int | None = None
    if src_kind == "file":
        if os.name == "posix":
            os.chmod(src, 0o640)
        os.utime(src, ns=(1_700_000_000_555_666_777, 1_700_000_000_555_666_777))
        expected_mtime_ns = src.stat().st_mtime_ns
    elif src_kind == "dir":
        _make_entry(src / "sub", "dir", "nested")
        if os.name == "posix":
            (src / "inner_link").symlink_to("marker.txt")
    if dest_kind != "absent":
        _make_entry(dest, dest_kind, "old-dest")

    with monkeypatch.context() as mp:
        if cross_device:
            _force_exdev(mp, src, dest, include_noreplace=True)
        if dest_kind != "absent" and not keep_backup:
            with pytest.raises(FileExistsError):
                move_file(src, dest, keep_backup=False, backup_suffix=".bak")
            assert os.path.lexists(src) and not os.path.lexists(bak)
            _assert_entry(dest, dest_kind, "old-dest")
            _assert_clean_dir(tmp_path)
            return
        move_file(src, dest, keep_backup=keep_backup, backup_suffix=".bak")

    assert not os.path.lexists(src)
    _assert_entry(dest, src_kind, payload)
    if src_kind == "file":
        assert dest.stat().st_mtime_ns == expected_mtime_ns
        if os.name == "posix":
            assert stat.S_IMODE(dest.stat().st_mode) == 0o640
    elif src_kind == "dir":
        _assert_entry(dest / "sub", "dir", "nested")
        if os.name == "posix":
            _assert_entry(dest / "inner_link", "symlink", "marker.txt")
    if dest_kind != "absent" and keep_backup:
        _assert_entry(bak, dest_kind, "old-dest")
    else:
        assert not os.path.lexists(bak)
    _assert_clean_dir(tmp_path)


def test_move_file_rejects_self_move_and_follows_parent_symlink_dev(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    src_dir = _make_entry(tmp_path / "self_dir", "dir", "intact")
    for dst, kb in ((src_dir / "sub", True), (src_dir / "nested" / "sub", False)):
        with pytest.raises(ValueError, match="into itself"):
            move_file(src_dir, dst, keep_backup=kb)
    assert not (src_dir / "nested").exists()
    if os.name != "posix":
        return

    real_lstat = os.lstat

    def _bump_dev(link_path: Path) -> Any:
        def _fake(p: PathArg, *a: Any, **kw: Any) -> Any:
            st = real_lstat(p, *a, **kw)
            if Path(p) != link_path:
                return st
            vals = list(st)
            vals[stat.ST_DEV] = st.st_dev + 999
            return os.stat_result(vals)

        return _fake

    dir_link = _make_entry(tmp_path / "dir_link", "symlink", str(src_dir))
    with monkeypatch.context() as mp:
        mp.setattr(os, "lstat", _bump_dev(dir_link))
        for dst, kb in ((dir_link / "sub", True), (dir_link / "nested" / "sub", False)):
            with pytest.raises(ValueError, match="into itself"):
                move_file(src_dir, dst, keep_backup=kb)
    assert not (src_dir / "nested").exists()

    t_dir = _make_entry(tmp_path / "real_target", "dir", "x")
    t_link = _make_entry(tmp_path / "target_link", "symlink", str(t_dir))
    src_file = _make_entry(tmp_path / "file.txt", "file", "fast-move")
    with monkeypatch.context() as mp:
        mp.setattr(os, "lstat", _bump_dev(t_link))
        _hook_copy(mp, _raiser(AssertionError("same-device move must not copy")))
        move_file(src_file, t_link / "moved.txt", keep_backup=False)
    assert not src_file.exists() and (t_dir / "moved.txt").read_text() == "fast-move"


def test_max_component_in_moved_tree_and_long_dest_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    if not hasattr(os, "pathconf"):
        pytest.skip("POSIX PC_NAME_MAX semantics")

    name_max = os.pathconf(tmp_path, "PC_NAME_MAX")
    assert name_max > 30
    src, dst, max_child = tmp_path / "src", tmp_path / "dst", "a" * name_max
    src.mkdir()
    (src / max_child).write_text("data")
    with monkeypatch.context() as mp:
        _force_exdev(mp, src, dst)
        move_file(src, dst)
    assert not src.exists() and (dst / max_child).read_text() == "data"

    for name, do_move in (("b" * (name_max - 4), True), ("é" * ((name_max - 4) // 2), False)):
        long_dest = _make_entry(tmp_path / name, "file", "v1")
        long_bak = _make_entry(tmp_path / (name + ".bak"), "file", "v0")
        atomic_write_text(long_dest, "v2", backup_suffix=".bak")
        assert long_dest.read_text() == "v2" and long_bak.read_text() == "v1"
        if do_move:
            long_src = _make_entry(tmp_path / "incoming.txt", "file", "v3")
            move_file(long_src, long_dest, keep_backup=True, backup_suffix=".bak")
            assert not long_src.exists() and long_dest.read_text() == "v3"
            assert long_bak.read_text() == "v2"
    _assert_clean_dir(tmp_path)


def test_nul_byte_paths_rejected_before_fs_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    src_dir = _make_entry(tmp_path / "src_dir", "dir", "payload")
    src_file = _make_entry(tmp_path / "src.txt", "file", "file-payload")
    monkeypatch.setattr(ctypes, "CDLL", _raiser(AssertionError("ctypes.CDLL must not be touched")))

    for s, d in ((src_dir, tmp_path / "d\x00x"), (tmp_path / "s\x00x", tmp_path / "d2")):
        with pytest.raises(ValueError, match="null byte"):
            move_file(s, d, keep_backup=False)
    with pytest.raises(ValueError, match="null byte"):
        move_file(src_file, tmp_path / "never_created" / "dest\x00ignored", keep_backup=False)
    with (
        pytest.raises(ValueError, match="null byte"),
        atomic_output_file(tmp_path / "never_atomic" / "out\x00ignored", make_parents=True),
    ):
        pass
    for helper in (move_to_backup, copy_to_backup):
        with pytest.raises(ValueError, match="null byte"):
            helper(tmp_path / "bad\x00name")
    assert not (tmp_path / "never_created").exists() and not (tmp_path / "never_atomic").exists()
    # Implementation-level check: _rename_noreplace_posix itself rejects NUL bytes before ctypes.
    import strif.strif as strif_mod

    with pytest.raises(ValueError, match="null byte"):
        strif_mod._rename_noreplace_posix(src_dir, tmp_path / "d\x00x")  # pyright: ignore[reportPrivateUsage]
    _assert_entry(src_dir, "dir", "payload")
    assert not os.path.lexists(tmp_path / "d")


@pytest.mark.parametrize("blocked", [["ctypes"], ["fcntl"], ["ctypes", "fcntl"]])
def test_import_and_core_ops_without_ctypes_or_fcntl(tmp_path: Path, blocked: list[str]):
    script = (
        f"import sys\nfor mod in {blocked!r}: sys.modules[mod] = None\n"
        f"from pathlib import Path\nimport strif\nroot = Path({str(tmp_path)!r})\n"
        "assert strif.clean_alphanum('a b') == 'a_b'\n"
        "f_src, f_dst = root / 'f_src.txt', root / 'f_dst.txt'\nf_src.write_text('ok')\n"
        "strif.move_file(f_src, f_dst, keep_backup=False)\n"
        "assert f_dst.read_text() == 'ok' and not f_src.exists()\n"
        "d_src, d_dst = root / 'd_src', root / 'd_dst'\n"
        "d_src.mkdir(); (d_src / 'x.txt').write_text('dir-ok')\n"
        "strif.move_file(d_src, d_dst, keep_backup=False)\n"
        "assert (d_dst / 'x.txt').read_text() == 'dir-ok' and not d_src.exists()\n"
        "with strif.temp_output_file(dir=root) as (_fd, p): assert p.exists()\n"
        "assert not p.exists()\n"
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows directory junctions")
def test_windows_junction_cross_volume_move_and_rmtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    winapi: Any = importlib.import_module("_winapi")
    external = _make_entry(tmp_path / "external_target", "dir", "must-survive")
    src_dir, dst_dir = _make_entry(tmp_path / "t_junc", "dir", "local"), tmp_path / "moved_tree"
    winapi.CreateJunction(str(external), str(src_dir / "junc"))
    with monkeypatch.context() as mp:
        _force_exdev(mp, src_dir, dst_dir)
        move_file(src_dir, dst_dir, keep_backup=True, backup_suffix=".bak")
    assert not src_dir.exists() and (dst_dir / "junc" / "marker.txt").read_text() == "must-survive"
    _assert_entry(dst_dir, "dir", "local")

    top_junc, moved_junc = tmp_path / "top_junc", tmp_path / "moved_junc"
    winapi.CreateJunction(str(external), str(top_junc))
    with monkeypatch.context() as mp:
        _force_exdev(mp, top_junc, moved_junc)
        move_file(top_junc, moved_junc, keep_backup=True, backup_suffix=".bak")
    assert not os.path.lexists(top_junc)
    rmtree_or_file(moved_junc)
    assert not os.path.lexists(moved_junc)
    _assert_entry(external, "dir", "must-survive")


# ---- Overlap rejection & valid backup restore ----


def test_move_file_overlap_and_traversal_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def assert_rejected(src: Path, dst: Path) -> None:
        with pytest.raises(ValueError, match="overlaps source"):
            move_file(src, dst, keep_backup=True, backup_suffix=".bak")

    # Direct backup-overlaps-source (relative, absolute, mixed, and case/hardlink alias).
    file_path = _make_entry(tmp_path / "file", "file", "live")
    bak_path = _make_entry(tmp_path / "file.bak", "file", "backup-src")
    upper_bak = tmp_path / "FILE.BAK"
    if not upper_bak.exists():
        os.link(bak_path, upper_bak)
    monkeypatch.chdir(tmp_path)
    for s, d in ((Path("file.bak"), Path("file")), (bak_path, file_path), (upper_bak, file_path)):
        assert_rejected(s, d)
    assert_rejected(Path("file.bak"), file_path)
    assert file_path.read_text() == "live" and bak_path.read_text() == "backup-src"

    # Backup ancestor overlap: files inside live data.bak -> live data.
    data = _make_entry(tmp_path / "data", "dir", "live")
    data_bak = _make_entry(tmp_path / "data.bak", "dir", "only-restore-copy")
    _make_entry(data_bak / "nested", "dir", "deep-copy")
    for src in (data_bak / "marker.txt", data_bak / "nested" / "marker.txt"):
        assert_rejected(src, data)
        _assert_entry(data, "dir", "live")
        _assert_entry(data_bak, "dir", "only-restore-copy")
        _assert_entry(data_bak / "nested", "dir", "deep-copy")
        _assert_clean_dir(tmp_path)
    if os.name != "posix":
        return

    # Symlink aliases, backup symlink containing src, D1/H1 link out of backup, and dest traversal.
    alias = _make_entry(tmp_path / "alias", "symlink", str(data_bak))
    other = _make_entry(tmp_path / "other", "file", "other-live")
    other_bak = _make_entry(tmp_path / "other.bak", "symlink", str(tmp_path / "real_store"))
    _make_entry(tmp_path / "real_store", "dir", "stored")
    ext_src = _make_entry(tmp_path / "source", "dir", "restore me")
    ext_other = _make_entry(tmp_path / "other_dir", "dir", "unrelated")
    (data_bak / "link").symlink_to(ext_src, target_is_directory=True)
    (data / "link").symlink_to(ext_other, target_is_directory=True)
    hop_alias = _make_entry(tmp_path / "hop_alias", "symlink", str(data_bak / "link"))
    real_dir = _make_entry(tmp_path / "rd", "dir", "inside")
    alias_real = _make_entry(tmp_path / "alias_real", "symlink", str(real_dir))
    lm = _make_entry(tmp_path / "lm", "symlink", str(ext_src))
    for src, dst in (
        (alias / "marker.txt", data),
        (other_bak / "marker.txt", other),
        (data_bak / "link" / "marker.txt", data),
        (hop_alias / "marker.txt", data),
        (real_dir / "marker.txt", real_dir),
        (alias_real / "marker.txt", real_dir),
        (lm / "marker.txt", lm),
    ):
        assert_rejected(src, dst)
    with monkeypatch.context() as mp:
        _force_exdev(mp, lm / "marker.txt", lm)
        assert_rejected(lm / "marker.txt", lm)
    assert other.read_text() == "other-live" and other_bak.is_symlink() and lm.is_symlink()
    assert not os.path.lexists(tmp_path / "lm.bak") and not os.path.lexists(tmp_path / "rd.bak")
    _assert_entry(ext_src, "dir", "restore me")
    _assert_entry(ext_other, "dir", "unrelated")
    _assert_clean_dir(tmp_path)


@pytest.mark.parametrize("kind", ["file", "dir"])
@pytest.mark.parametrize("cross_device", [False, True])
def test_move_file_restore_backup_when_dest_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, cross_device: bool
):
    # G6: Restoring backup -> missing dest succeeds; concurrent dest creation raises FileExistsError.
    dest = tmp_path / "config.json"
    bak = _make_entry(tmp_path / "config.json.bak", kind, "restored")
    with monkeypatch.context() as mp:
        if cross_device:
            _force_exdev(mp, bak, dest, include_noreplace=True)
        move_file(bak, dest, keep_backup=True, backup_suffix=".bak")
    assert not os.path.lexists(bak)
    _assert_entry(dest, kind, "restored")
    _assert_clean_dir(tmp_path)
    if kind == "file" and not cross_device:
        d2, b2 = tmp_path / "c2.json", _make_entry(tmp_path / "c2.json.bak", "file", "bak-src")
        with monkeypatch.context() as mp:
            raced = _race_on_mkdir(mp, d2.parent, lambda: d2.write_text("concurrent-dest"))
            with pytest.raises(FileExistsError):
                move_file(b2, d2, keep_backup=True, backup_suffix=".bak")
        assert raced and b2.read_text() == "bak-src" and d2.read_text() == "concurrent-dest"


# ---- No-clobber races, POSIX native syscall, and fallbacks ----


def test_move_file_no_clobber_races_and_native_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. Cross-device no-clobber race (all platforms, file & dir racers).
    for racer_kind in ("file", "dir"):
        r_src = _make_entry(tmp_path / f"rsrc_{racer_kind}.txt", "file", "mover")
        r_dst, raced = tmp_path / f"rdst_{racer_kind}", list[bool]()

        def spawn_racer(d: Path = r_dst, k: str = racer_kind, box: list[bool] = raced) -> None:
            if not box:
                box.append(True)
                _make_entry(d, k, "racer-data")

        with monkeypatch.context() as mp:
            _force_exdev(mp, r_src, r_dst, include_noreplace=True, include_link=True)
            _hook_copy(mp, spawn_racer)
            with pytest.raises(FileExistsError):
                move_file(r_src, r_dst, keep_backup=False)
        assert raced and r_src.read_text() == "mover"
        _assert_entry(r_dst, racer_kind, "racer-data")
        _assert_clean_dir(tmp_path)
    if os.name != "posix":
        return

    forbid_rename = _raiser(AssertionError("overwriting os.rename() must never be called"))
    # 2. Single-step native syscall avoids os.unlink; concurrent empty dir rejected atomically.
    fast_src = _make_entry(tmp_path / "fast_src.txt", "file", "mover")
    src = tmp_path / "fast_dst.txt"
    with monkeypatch.context() as mp:
        mp.setattr(os, "unlink", _raiser(AssertionError("single-step rename must not unlink")))
        move_file(fast_src, src, keep_backup=False)
    assert not fast_src.exists() and src.read_text() == "mover"
    src_dir, dst_dir = _make_entry(tmp_path / "src_dir", "dir", "dir-payload"), tmp_path / "dst_dir"
    with monkeypatch.context() as mp:
        mp.setattr(os, "rename", forbid_rename)
        raced_dir = _race_on_mkdir(mp, dst_dir.parent, lambda: os.mkdir(dst_dir))
        with pytest.raises(FileExistsError):
            move_file(src_dir, dst_dir, keep_backup=False)
    assert raced_dir and dst_dir.is_dir() and not list(dst_dir.iterdir())
    move_file(src_dir, tmp_path / "fresh_dir", keep_backup=False)
    assert not src_dir.exists()
    _assert_entry(tmp_path / "fresh_dir", "dir", "dir-payload")

    # 3. Late writer on ENOTSUP (direct & EXDEV) and dual syscall+os.link ENOTSUP fail safely.
    for cross_device in (False, True):
        dst = tmp_path / f"dst_{cross_device}.txt"

        def hook(s: Path, d: Path, *, t: Path = dst, xdev: bool = cross_device) -> int | None:
            if xdev and (s, d) == (src, t):
                return errno.EXDEV
            if d == t:
                t.write_text("late-writer")
                return errno.ENOTSUP
            return None

        with monkeypatch.context() as mp:
            mp.setattr(os, "rename", forbid_rename)
            mp.setattr(ctypes, "CDLL", _make_fake_noreplace_cdll(hook))
            with pytest.raises(FileExistsError):
                move_file(src, dst, keep_backup=False)
        assert src.read_text() == "mover" and dst.read_text() == "late-writer"
    dst_e = tmp_path / "dst_enotsup.txt"

    def link_enotsup(*_a: object, **_kw: object) -> None:
        dst_e.write_text("preserved-racer")
        raise OSError(errno.ENOTSUP, "hardlinks unsupported")

    with monkeypatch.context() as mp:
        mp.setattr(os, "rename", forbid_rename)
        mp.setattr(os, "link", link_enotsup)
        mp.setattr(ctypes, "CDLL", _make_fake_noreplace_cdll(lambda _s, _d: errno.ENOTSUP))
        with pytest.raises(OSError) as exc_info:
            move_file(src, dst_e, keep_backup=False)
    assert exc_info.value.errno == errno.ENOTSUP and dst_e.read_text() == "preserved-racer"
    _assert_clean_dir(tmp_path)


def test_no_clobber_posix_fallbacks_unlink_and_missing_os_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    if os.name != "posix":
        pytest.skip("POSIX no-clobber fallback semantics")

    _disable_native_noreplace(monkeypatch)
    # 1. Fallback 2-step link/symlink + unlink failure preserves a competing writer at dst.
    real_unlink = os.unlink
    for kind in ("file", "symlink"):
        u_src = _make_entry(tmp_path / f"us_{kind}", kind, "orig" if kind == "file" else "t_orig")
        u_dst = tmp_path / f"ud_{kind}"

        def fail_unlink(
            p: PathArg, *a: Any, cs: Path = u_src, cd: Path = u_dst, ck: str = kind, **kw: Any
        ) -> None:
            if Path(p) == cs:
                os.replace(_make_entry(tmp_path / f"comp_{ck}", "file", "competing-writer"), cd)
                raise PermissionError(errno.EACCES, "cannot unlink src", str(cs))
            real_unlink(p, *a, **kw)

        with monkeypatch.context() as mp:
            mp.setattr(os, "unlink", fail_unlink)
            with pytest.raises(PermissionError):
                move_file(u_src, u_dst, keep_backup=False)
        assert os.path.lexists(u_src)
        _assert_entry(u_dst, "file", "competing-writer")

    # 2. Dir mkdir+rename, empty-dir collision, racer populating reserved dir, and EXDEV dir move.
    src_dir, dst_dir = _make_entry(tmp_path / "sd", "dir", "portable"), tmp_path / "dd"
    move_file(src_dir, dst_dir, keep_backup=False)
    assert not src_dir.exists()
    _assert_entry(dst_dir, "dir", "portable")
    empty, raced_dst, exdev_dst = tmp_path / "empty", tmp_path / "raced", tmp_path / "exdev"
    real_rename = os.rename
    empty.mkdir()
    with pytest.raises(FileExistsError):
        move_file(dst_dir, empty, keep_backup=False)
    assert empty.is_dir() and not list(empty.iterdir())

    def populate_reserved(s: PathArg, d: PathArg) -> None:
        if (Path(s), Path(d)) == (dst_dir, raced_dst):
            (raced_dst / "racer.txt").write_text("racer-kept")
        real_rename(s, d)

    with monkeypatch.context() as mp:
        mp.setattr(os, "rename", populate_reserved)
        with pytest.raises(FileExistsError):
            move_file(dst_dir, raced_dst, keep_backup=False)
    assert (raced_dst / "racer.txt").read_text() == "racer-kept"
    with monkeypatch.context() as mp:
        _force_exdev(mp, dst_dir, exdev_dst, include_rename=True)
        move_file(dst_dir, exdev_dst, keep_backup=False)
    assert not dst_dir.exists()
    _assert_entry(exdev_dst, "dir", "portable")

    # 3. Directory rollback on EIO and missing os.link (Emscripten/Pyodide) -> OSError(ENOTSUP).
    new_dir = _make_entry(tmp_path / "new_dir", "dir", "incoming")
    live_dir = _make_entry(tmp_path / "live_dir", "dir", "live")
    bak_dir = _make_entry(tmp_path / "live_dir.bak", "dir", "prior")
    with monkeypatch.context() as mp:
        _fail_path_replace(mp, OSError(errno.EIO, "commit EIO"), target=live_dir)
        for op in (
            lambda: copytree_atomic(new_dir, live_dir, force=True),
            lambda: move_file(new_dir, live_dir, keep_backup=True, backup_suffix=".bak"),
        ):
            with pytest.raises(OSError) as exc_eio:
                op()
            assert exc_eio.value.errno == errno.EIO
    for p, txt in ((new_dir, "incoming"), (live_dir, "live"), (bak_dir, "prior")):
        _assert_entry(p, "dir", txt)
    f_src = _make_entry(tmp_path / "no_link_src.txt", "file", "file-data")
    with monkeypatch.context() as mp:
        mp.delattr(os, "link", raising=False)
        with pytest.raises(OSError) as exc_nolink:
            move_file(f_src, tmp_path / "no_link_dst.txt", keep_backup=False)
    assert exc_nolink.value.errno == errno.ENOTSUP and f_src.read_text() == "file-data"
    _assert_clean_dir(tmp_path)


# ---- Backup commit faults, rollback, interrupts, and cleanup warnings ----


@pytest.mark.parametrize("prev_kind", ["file", "dir"])
@pytest.mark.parametrize("incoming_kind", ["file", "dir"])
@pytest.mark.parametrize("op", ["copy", "move"])
def test_backup_commit_eio_preserves_all_combinations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prev_kind: str, incoming_kind: str, op: str
):
    src = _make_entry(tmp_path / "item", incoming_kind, "incoming")
    bak = _make_entry(tmp_path / "item.bak", prev_kind, "previous")
    with monkeypatch.context() as mp:
        hits = _fail_path_replace(mp, OSError(errno.EIO, "simulated commit EIO"), target=bak)
        with pytest.raises(OSError) as exc_info:
            (copy_to_backup if op == "copy" else move_to_backup)(src, backup_suffix=".bak")
    assert exc_info.value.errno == errno.EIO and hits
    _assert_entry(src, incoming_kind, "incoming")
    _assert_entry(bak, prev_kind, "previous")
    _assert_clean_dir(tmp_path)


@pytest.mark.parametrize("dest_kind", ["file", "dir"])
@pytest.mark.parametrize("stage", ["backup_prep_eio", "exdev_enospc_copy", "exdev_eio_commit"])
def test_move_file_backup_prep_and_exdev_faults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dest_kind: str, stage: str
):
    src = _make_entry(tmp_path / "src.txt", "file", "incoming")
    dest = _make_entry(tmp_path / "dest", dest_kind, "live-dest")
    prior_bak = _make_entry(tmp_path / "dest.bak", "file", "prior-bak")
    seen_live: list[bool] = []

    def check_live() -> None:
        _assert_entry(dest, dest_kind, "live-dest")
        seen_live.append(True)
        if stage == "exdev_enospc_copy":
            raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as mp:
        if stage == "backup_prep_eio":
            _fail_path_replace(mp, OSError(errno.EIO, "backup rename EIO"), target=prior_bak)
        else:
            _force_exdev(mp, src, dest)
            _hook_copy(mp, check_live)
            if stage == "exdev_eio_commit":
                _fail_path_replace(
                    mp, OSError(errno.EIO, "commit EIO"), target=dest, exclude_src=src
                )
        with pytest.raises(OSError) as exc_info:
            move_file(src, dest, keep_backup=True, backup_suffix=".bak")

    assert exc_info.value.errno == (errno.ENOSPC if stage == "exdev_enospc_copy" else errno.EIO)
    assert stage == "backup_prep_eio" or seen_live
    assert src.read_text() == "incoming" and prior_bak.read_text() == "prior-bak"
    _assert_entry(dest, dest_kind, "live-dest")
    if stage == "backup_prep_eio":
        with pytest.raises(OSError):
            move_file(src, dest, keep_backup=True, backup_suffix=".b" * 300)
        _assert_entry(dest, dest_kind, "live-dest")
    _assert_clean_dir(tmp_path)


@pytest.mark.parametrize(
    "scenario", ["rollback_eacces", "concurrent_bak_file", "concurrent_bak_dir"]
)
def test_move_file_rollback_double_fault_and_concurrent_backup_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
):
    # C4: Rollback double-fault or concurrent backup replacement reports surviving recovery paths.
    dest_kind = "dir" if scenario == "concurrent_bak_dir" else "file"
    src = _make_entry(tmp_path / "src", "file", "incoming")
    dest = _make_entry(tmp_path / "dest", dest_kind, "live")
    dest_bak = _make_entry(tmp_path / "dest.bak", "file", "prior-bak")
    real_replace, real_rename = os.replace, os.rename

    def fail_commit(s: Path, d: Path) -> None:
        if (s, d) == (src, dest):
            if scenario != "rollback_eacces":
                if dest_kind == "dir":
                    real_replace(dest_bak, tmp_path / "displaced_by_other_writer")
                real_replace(_make_entry(tmp_path / "cw.tmp", "file", "new writer"), dest_bak)
            raise OSError(errno.EIO, "simulated commit EIO")

    def rollback_err(s: Path, d: Path) -> int | None:
        return errno.EACCES if d == dest_bak and s.name.endswith(".old") else None

    def fail_rename(s: PathArg, d: PathArg) -> None:
        if rollback_err(Path(s), Path(d)) is not None:
            raise OSError(errno.EACCES, "rollback blocked")
        real_rename(s, d)

    with monkeypatch.context() as mp:
        _hook_os_replace(mp, before=fail_commit)
        if scenario == "rollback_eacces":
            if os.name == "posix":
                mp.setattr(ctypes, "CDLL", _make_fake_noreplace_cdll(rollback_err))
            else:
                mp.setattr(os, "rename", fail_rename)
        with pytest.raises(OSError, match="surviving recovery paths") as exc_info:
            move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    old_files = list(tmp_path.glob(".dest.bak.*.old"))
    assert isinstance(exc_info.value.__cause__, OSError)
    assert exc_info.value.__cause__.errno == errno.EIO and src.read_text() == "incoming"
    assert len(old_files) == 1 and old_files[0].read_text() == "prior-bak"
    assert old_files[0].name in str(exc_info.value)
    assert dest.read_text() == "live" if scenario == "rollback_eacces" else not dest.exists()
    assert scenario == "rollback_eacces" or dest_bak.read_text() == "new writer"


@pytest.mark.parametrize(
    "case",
    [
        "same_device_file",
        "same_device_dir",
        "exdev_file",
        "post_commit_recreated_src",
        "clean_rollback",
        "occupied_dest",
        "atomic_write_text_backup",
        "dir_replace_force",
        "displace_dest_interrupt",
        "displace_backup_interrupt",
        "same_inode_hardlink",
    ],
)
def test_commit_and_rollback_interrupts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str):
    # Keep all 11 interrupt cases in one table-driven test for G1 & H2 coverage.
    if case in ("displace_dest_interrupt", "displace_backup_interrupt"):
        is_bak = case == "displace_backup_interrupt"
        dest = _make_entry(tmp_path / "out", "file" if is_bak else "dir", "before")
        bak = _make_entry(tmp_path / "out.bak", "file", "prior") if is_bak else None
        displace_src = bak if is_bak else dest

        def after_displace(s: Path, d: Path) -> None:
            if s == displace_src and d.name.endswith(".old"):
                raise KeyboardInterrupt(case)

        with monkeypatch.context() as mp:
            _hook_os_replace(mp, after=after_displace)
            with pytest.raises(KeyboardInterrupt, match=case):
                if is_bak:
                    atomic_write_text(dest, "after", backup_suffix=".bak")
                else:
                    with atomic_output_file(dest, force=True) as tmp:
                        tmp.write_text("after")
        _assert_entry(dest, "file" if is_bak else "dir", "before")
        if bak is not None:
            assert bak.read_text() == "prior"
        _assert_clean_dir(tmp_path)
        return
    if case in ("atomic_write_text_backup", "dir_replace_force"):
        is_force = case == "dir_replace_force"
        dest = _make_entry(tmp_path / "out", "dir" if is_force else "file", "before")
        bak = None if is_force else _make_entry(tmp_path / "out.bak", "file", "prior")

        def after_dest(_s: Path, d: Path) -> None:
            if d == dest:
                raise KeyboardInterrupt(case)

        with monkeypatch.context() as mp:
            _hook_os_replace(mp, after=after_dest)
            with pytest.raises(KeyboardInterrupt, match=case):
                if is_force:
                    with atomic_output_file(dest, force=True) as tmp:
                        tmp.write_text("after")
                else:
                    atomic_write_text(dest, "after", backup_suffix=".bak")
        _assert_entry(dest, "file", "after")
        assert bak is None or bak.read_text() == "before"
        _assert_clean_dir(tmp_path)
        return
    if case == "same_inode_hardlink":
        src = _make_entry(tmp_path / "a.txt", "file", "shared")
        dest, bak, real_unlink = tmp_path / "b.txt", tmp_path / "b.txt.bak", os.unlink
        os.link(src, dest)

        def interrupt_unlink(p: PathArg, *a: Any, **kw: Any) -> None:
            real_unlink(p, *a, **kw)
            if Path(p) == src:
                raise KeyboardInterrupt(case)

        with monkeypatch.context() as mp:
            mp.setattr(os, "unlink", interrupt_unlink)
            with pytest.raises(KeyboardInterrupt, match=case):
                move_file(src, dest, keep_backup=True, backup_suffix=".bak")
        assert not src.exists() and dest.read_text() == "shared" and bak.read_text() == "shared"
        _assert_clean_dir(tmp_path)
        return

    kind = "dir" if case == "same_device_dir" else "file"
    src = _make_entry(tmp_path / "src", kind, "new")
    dest = _make_entry(tmp_path / "dest", kind, "old")
    bak = _make_entry(tmp_path / "dest.bak", kind, "older")
    is_exdev, is_rb = case == "exdev_file", case in ("clean_rollback", "occupied_dest")

    def before_step(s: Path, d: Path) -> None:
        if is_exdev and (s, d) == (src, dest):
            raise OSError(errno.EXDEV, "Cross-device link")

    def after_step(s: Path, d: Path) -> None:
        if is_rb and (s, d) == (dest, bak):
            if case == "occupied_dest":
                dest.write_text("racer")
            raise KeyboardInterrupt(case)
        if not is_rb and ((d == dest and s != src) if is_exdev else ((s, d) == (src, dest))):
            if case == "post_commit_recreated_src":
                src.write_text("recreated-src")
            raise KeyboardInterrupt(case)

    with monkeypatch.context() as mp:
        _hook_os_replace(mp, before=before_step, after=after_step)
        with pytest.raises(KeyboardInterrupt, match=case) as exc_info:
            move_file(src, dest, keep_backup=True, backup_suffix=".bak")
    if case == "clean_rollback":
        for p, txt in ((src, "new"), (dest, "old"), (bak, "older")):
            _assert_entry(p, "file", txt)
    elif case == "occupied_dest":
        notes = "\n".join(getattr(exc_info.value, "__notes__", []))
        old_files = list(tmp_path.glob(".dest.bak.*.old"))
        assert "surviving recovery paths" in notes and old_files[0].name in notes
        assert len(old_files) == 1 and old_files[0].read_text() == "older"
        assert dest.read_text() == "racer" and bak.read_text() == "old"
        return
    else:
        _assert_entry(dest, kind, "new")
        _assert_entry(bak, kind, "old")
        if case == "post_commit_recreated_src":
            assert src.read_text() == "recreated-src"
        elif not is_exdev:
            assert not src.exists()
    _assert_clean_dir(tmp_path)


@pytest.mark.parametrize("prior_kind", ["file", "dir"])
def test_post_commit_displaced_cleanup_failure_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prior_kind: str
):
    # G8: Failure deleting a post-commit displaced .old entry warns instead of raising.
    dest = _make_entry(tmp_path / "live.txt", "file", "v1")
    bak = _make_entry(tmp_path / "live.txt.bak", prior_kind, "v0")

    def fail_old(real_fn: Any) -> Any:
        def _wrapped(p: PathArg, *a: Any, **kw: Any) -> Any:
            if Path(p).name.endswith(".old"):
                raise PermissionError(errno.EACCES, "cannot delete displaced", str(p))
            return real_fn(p, *a, **kw)

        return _wrapped

    with monkeypatch.context() as mp:
        mp.setattr(os, "unlink", fail_old(os.unlink))
        mp.setattr(shutil, "rmtree", fail_old(shutil.rmtree))
        with pytest.warns(RuntimeWarning, match=r"Failed to clean up displaced path.*\.old"):
            atomic_write_text(dest, "v2", backup_suffix=".bak")
    leftovers = list(tmp_path.glob(".*.old"))
    assert dest.read_text() == "v2" and bak.read_text() == "v1" and len(leftovers) == 1
    rmtree_or_file(leftovers[0])
