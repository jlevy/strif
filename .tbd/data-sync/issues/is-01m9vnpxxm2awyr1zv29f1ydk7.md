---
type: is
id: is-01m9vnpxxm2awyr1zv29f1ydk7
title: "Verify PR #18 fixes for Review B on f668884"
kind: task
status: closed
priority: 1
version: 4
definition:
  text: |
    <!-- tbd:review v=1 id=C kind=follow-up pr=18 round=2 head=f66888418fe1ed77ca42556a8feb3e567590bd06 base=3a0371afde20ca914cada95b906b0fd758494e91 -->
    **Review C** (follow-up review, round 2) · head `f668884` · base
    `test/focused-coverage-and-docs` at `3a0371a`\
    Reviewer · Codex (GPT-6, session defaults) · Independent GitHub comment-only review\
    Coverage · All five files changed in the
    [three fix commits](https://github.com/jlevy/strif/compare/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679...f66888418fe1ed77ca42556a8feb3e567590bd06)
    and all ten
    [Review B dispositions](https://github.com/jlevy/strif/pull/18#issuecomment-7720106050)\
    Tests run · `make check` and `make verify-package` passed.
    On macOS, 72 project tests and the 13 original independent cases passed on each of
    Python 3.11 and 3.14.
    [All 11 CI checks passed](https://github.com/jlevy/strif/actions/runs/49439453944).

    **Hold stack #16.** The exact examples from
    [Review B at `1fd7b25`](https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541)
    now pass. I found four data-loss paths in the surrounding code.
    The clearest one needs no concurrency or injected error.
    Restoring `data.bak/item` over `data` can return success with the wrong bytes and delete
    the only copy of the input.

    ## Findings

    The inline comments give the cause and proposed fix for each finding.
    All eight additional tests below failed at this head on both Python versions.
    C1, C4, C5 and C7 passed on the previous head.
    C2 (two variants), C3 and C6 failed on both revisions.

    - **C1 · Blocker** Backup rotation can destroy the file being restored
      ([`src/strif/strif.py:919`](https://github.com/jlevy/strif/blob/f66888418fe1ed77ca42556a8feb3e567590bd06/src/strif/strif.py#L919))
    - **C2 · Blocker** Source cleanup can unlink another writer’s file
      ([`src/strif/strif.py:960`](https://github.com/jlevy/strif/blob/f66888418fe1ed77ca42556a8feb3e567590bd06/src/strif/strif.py#L960))
    - **C3 · Blocker** Cross-device cleanup deletes children added after the copy
      ([`src/strif/strif.py:987`](https://github.com/jlevy/strif/blob/f66888418fe1ed77ca42556a8feb3e567590bd06/src/strif/strif.py#L987))
    - **C4 · Blocker** Failed publication can erase a concurrent backup
      ([`src/strif/strif.py:617`](https://github.com/jlevy/strif/blob/f66888418fe1ed77ca42556a8feb3e567590bd06/src/strif/strif.py#L617))
    - **C5 · High** The native rename silently truncates a path at NUL
      ([`src/strif/strif.py:502`](https://github.com/jlevy/strif/blob/f66888418fe1ed77ca42556a8feb3e567590bd06/src/strif/strif.py#L502))
    - **C6 · Medium** Distinct dynamic format tokens still share one sample
      ([`src/strif/string_template.py:206`](https://github.com/jlevy/strif/blob/f66888418fe1ed77ca42556a8feb3e567590bd06/src/strif/string_template.py#L206))
    - **C7 · Medium** Clamping hides invalid literal widths
      ([`src/strif/string_template.py:51`](https://github.com/jlevy/strif/blob/f66888418fe1ed77ca42556a8feb3e567590bd06/src/strif/string_template.py#L51))

    ## Inline findings

    **C1 · Blocker · Backup rotation can destroy the file being restored**

    Create directories `data` and `data.bak` with `data/item` containing `current` and
    `data.bak/item` containing the only restore copy.
    `move_file('data.bak/item', 'data', backup_suffix='.bak')` returns success with `data`
    containing `current`. The restore copy is gone.
    This worked at `1fd7b25` and needs no injected error or second writer.

    `_paths_overlap` rules out different parents.
    Line 914 moves the source’s ancestor aside, this rename makes the old live tree
    addressable under the original source path, line 929 moves the wrong child, and line 935
    deletes the real input.

    **Fix** · Before moving anything, reject a backup that contains the source, accounting
    for parent aliases, or stage the actual source independently.
    Add the two-tree test below and require either a correct restore or an unchanged
    filesystem on refusal.

    **C2 · Blocker · Source cleanup can unlink another writer’s file**

    B4’s new check catches a replacement made before `lstat`. A replacement after that check
    still gets unlinked.
    I used `os.replace(other, src)` immediately before the real `unlink(src)` and got a
    successful move with only the old bytes at `dest`. The new bytes vanished.
    This also happens on the same-device `keep_backup=False` path at line 771. The symlink
    branch at line 776 has the same unconditional unlink.

    **Fix** · Use an atomic no-replace move where available.
    For cleanup after publication, claim the entry under a private sibling name, verify the
    claimed identity against the object actually published, and delete only a match.
    If it differs, restore without replacing any new occupant or report the recovery path.
    A second pathname check leaves the same race.

    **C3 · Blocker · Cross-device cleanup deletes children added after the copy**

    I forced `EXDEV`, let staging finish, and created `source/new` immediately before the
    staged tree was published.
    The root inode still matched, so `rmtree` deleted `new`. The move returned success and
    the destination contained only `initial`. Moving the tree to `.moving` after copying
    protects the root name but cannot establish which children were copied.

    **Fix** · Claim the source tree before copying with a recoverable failure path, or track
    the entries copied and remove only verified entries.
    Preserve unaccounted-for children and surface a partial move if the tree changed.
    Add a test that writes a new child after staging.

    **C4 · Blocker · Failed publication can erase a concurrent backup**

    After the temporary hard link became `dest.bak`, another writer replaced that name.
    I then injected `EIO` at `os.replace(src, dest)`. Rollback removed the writer’s file and
    restored the prior backup.
    No copy of the writer’s bytes survived.
    At `1fd7b25` the same publication failure preserved the writer’s replacement.

    **Fix** · Track which backup this operation installed.
    Claim and verify it before deleting it, and restore displaced entries with no-replace
    semantics. If ownership changed, preserve the other writer’s data and identify any
    recovery paths in the exception.
    An unconditional `os.replace` during restoration can also overwrite a later arrival.

    **C5 · High · The native rename silently truncates a path at NUL**

    On macOS, `move_file(directory, "dest\0ignored", keep_backup=False)` succeeds and moves
    the directory to `dest`. The Python rename at `1fd7b25` raised `ValueError` and left the
    source alone. The new `c_char_p` arguments stop at the embedded NUL, so the kernel
    receives a different path.

    **Fix** · Reject embedded NULs before any directory creation or rename.
    Validate both encoded arguments before passing them to the native function.
    Test that the source survives and the truncated destination stays absent.

    **C6 · Medium · Distinct dynamic format tokens still share one sample**

    `"{x:*{align}{sign}8{kind}}".format(x=42, align=">", sign="+", kind="d")` yields
    `*****+42`. With `x` declared as `int` and the others as `str`, `StringTemplate` rejects
    it at construction. The new trailing candidates fix B9’s original example, but `align`
    and `sign` always receive the same `str_default`. No candidate can supply these two
    distinct tokens.

    **Fix** · Validate the known structure and defer value-dependent checks where the
    current samples cannot establish invalidity.
    Keep the existing rejections for provably invalid combinations and avoid exponential
    candidate expansion.

    **C7 · Medium · Clamping hides invalid literal widths**

    `StringTemplate("{x:" + "9" * 26 + "}", ["x"])` now succeeds.
    Rendering with `x="a"` always fails with `ValueError` for too many decimal digits.
    Native formatting and the previous constructor both reject the literal.
    Clamping the run to `1` hides a parser error.

    **Fix** · Check numeric overflow in literal width and precision fields before
    substituting a bounded sample.
    A bounded digit scan can do this without formatting the original width.
    Retain the B7 allocation tests and add an invalid-width case.

    ## Review B verification

    | Finding | Result at `f668884` |
    | --- | --- |
    | B1 · Late destination writer | The collision case passes. The POSIX fallback uses an exclusive kernel rename where available. Keep the new race tests. C5 covers a separate input error at that boundary. |
    | B2 · Move into source tree | Confirmed. The resolved destination parent is checked before mutation, including through a symlink. |
    | B3 · Competing destination replacement | Confirmed. A failed source unlink preserves a replacement at the destination. C2 concerns the source name. |
    | B4 · Cross-device source replacement | **Partial.** The original file-to-directory substitution is caught. A later source replacement and changes inside the same directory still lose data (C2, C3). |
    | B5 · Backup preparation and rollback | **Partial.** The original backup failures preserve the source, and the double-fault test reports recovery paths. Rotation and rollback introduce C1 and C4. |
    | B6 · Blocking special files | Confirmed for the FIFO case and the new direct and symlink checks. |
    | B7 · Large validation samples | The original excessive width is bounded. Preserve that protection while fixing C7. |
    | B8 · Hard-link aliases | Confirmed for both original alias arrangements. |
    | B9 · Dynamic presentation types | **Partial.** The original `{x:.2{kind}}` renders correctly. Independent dynamic tokens still fail (C6). |
    | B10 · Reused descriptors | Confirmed on macOS. The README correctly limits the Windows guarantee to different files. With the POSIX probe disabled on macOS, reopening the same file still led to `EBADF`. I did not run this case on native Windows. |

    The five lower layers and their order are unchanged.
    The three deferred installer issues from #11 and the three documented compatibility
    decisions from #12 and #13 retain their previous dispositions.
    This follow-up covers the fixes on #18.

    ## What to keep and what to recheck

    Keep the original 13 regression cases.
    For the next correctness review, check which file each operation owns at publication,
    rollback and cleanup.
    The README’s recovery guarantees should cover what happens when a source or backup name
    changes during those steps.
    The template checks should preserve bounded memory while distinguishing invalid literals
    from valid dynamic inputs.

    <details>
    <summary>Eight independent pytest cases for C1–C7</summary>

    Run these separately against the checkout on a disposable POSIX filesystem.
    C1 and C5 use ordinary filesystem calls.
    C2–C4 inject specific interleavings or errors at the real filesystem operations.
    Retarget those hooks if the implementation changes.
    The test functions follow the finding order.

    ```python
    """Independent Review C checks for strif PR 18. Run on a disposable POSIX filesystem."""
    import errno
    import os

    import pytest

    from strif import StringTemplate, move_file


    def test_nested_restore(tmp_path):
        live, backup = tmp_path / "data", tmp_path / "data.bak"
        live.mkdir()
        backup.mkdir()
        src = backup / "item"
        src.write_text("only restore copy")
        (live / "item").write_text("current")
        try:
            move_file(src, live, backup_suffix=".bak")
        except (ValueError, OSError):
            assert src.read_text() == "only restore copy"
            assert (live / "item").read_text() == "current"
        else:
            assert live.read_text() == "only restore copy"
            assert (backup / "item").read_text() == "current"


    @pytest.mark.parametrize("cross_device", [False, True])
    def test_new_source_at_unlink(tmp_path, monkeypatch, cross_device):
        src, dst, other = (tmp_path / name for name in ("source", "dest", "other"))
        src.write_text("initial")
        other.write_text("new writer")
        link, unlink = os.link, os.unlink

        def simulate_exdev(a, b, *args, **kwargs):
            if cross_device and a == src:
                raise OSError(errno.EXDEV, "simulate another volume")
            return link(a, b, *args, **kwargs)

        def publish_new_source(path, *args, **kwargs):
            if path == src:
                os.replace(other, src)
            return unlink(path, *args, **kwargs)

        monkeypatch.setattr(os, "link", simulate_exdev)
        monkeypatch.setattr(os, "unlink", publish_new_source)
        try:
            move_file(src, dst, keep_backup=False)
        except OSError:
            pass
        assert dst.read_text() == "initial"
        assert any(p.is_file() and p.read_text() == "new writer" for p in tmp_path.iterdir())


    def test_new_child_after_copy(tmp_path, monkeypatch):
        src, dst = tmp_path / "source", tmp_path / "dest"
        src.mkdir()
        (src / "initial").write_text("initial")
        replace = os.replace

        def write_at_publish(a, b, *args, **kwargs):
            if a == src and b == dst:
                raise OSError(errno.EXDEV, "simulate another volume")
            if b == dst and a != src:
                src.mkdir(exist_ok=True)
                (src / "new").write_text("new writer")
            return replace(a, b, *args, **kwargs)

        monkeypatch.setattr(os, "replace", write_at_publish)
        try:
            move_file(src, dst)
        except OSError:
            pass
        assert (dst / "initial").read_text() == "initial"
        assert any(p.read_text() == "new writer" for p in tmp_path.rglob("new"))


    def test_concurrent_backup_on_rollback(tmp_path, monkeypatch):
        src, dst = tmp_path / "source", tmp_path / "dest"
        backup, other = tmp_path / "dest.bak", tmp_path / "other"
        for path, data in [(src, "input"), (dst, "live"), (backup, "prior"), (other, "new writer")]:
            path.write_text(data)
        replace = os.replace

        def fail_at_publish(a, b, *args, **kwargs):
            if a == src and b == dst:
                replace(other, backup)
                raise OSError(errno.EIO, "simulated publication failure")
            return replace(a, b, *args, **kwargs)

        monkeypatch.setattr(os, "replace", fail_at_publish)
        with pytest.raises(OSError):
            move_file(src, dst, backup_suffix=".bak")
        assert src.read_text() == "input"
        assert dst.read_text() == "live"
        assert backup.read_text() == "new writer"


    def test_nul_destination(tmp_path):
        src = tmp_path / "source"
        src.mkdir()
        (src / "item").write_text("input")
        with pytest.raises((ValueError, OSError)):
            move_file(src, tmp_path / "dest\0ignored", keep_backup=False)
        assert (src / "item").read_text() == "input"
        assert not (tmp_path / "dest").exists()


    def test_independent_format_tokens():
        fmt = "{x:*{align}{sign}8{kind}}"
        fields = [("x", int), ("align", str), ("sign", str), ("kind", str)]
        values = dict(x=42, align=">", sign="+", kind="d")
        assert fmt.format(**values) == "*****+42"
        assert StringTemplate(fmt, fields).format(**values) == "*****+42"


    def test_invalid_static_width():
        fmt = "{x:" + "9" * 26 + "}"
        with pytest.raises(ValueError):
            fmt.format(x="a")
        with pytest.raises(ValueError):
            StringTemplate(fmt, ["x"])
    ```

    </details>

    <!-- This document follows common-doc-guidelines.md.
    See github.com/jlevy/practical-prose and review guidelines before editing.
    -->
  source: inline
delegate: codex@macbookpro
labels: []
dependencies: []
parent_id: is-01m9tvv45xxs6z0y8f8rays90d
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:40:12.847Z
updated_at: 2026-12-15T01:49:07.048Z
started_at: 2026-12-15T01:40:46.763Z
closed_at: 2026-12-15T01:49:07.048Z
close_reason: Follow-up Review C posted and verified at https://github.com/jlevy/strif/pull/18#pullrequestreview-6342916483 on f668884. All 13 original cases pass, eight additional cases fail on 3.11 and 3.14. Four blockers, one high, two medium. Hold the stack.
resolution: null
duplicate_of: null
---
Check B1–B10 against the latest three commits, replay the independent regression cases and check the new failure paths. Report without changing the product.
