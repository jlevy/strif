---
type: is
id: is-01m9vkd68yjdp60kjnbet3yca2
title: "Independently verify all Stack #16 review findings against PR #18 and review the final diff"
kind: task
status: closed
priority: 1
version: 7
definition:
  text: |
    <!-- tbd:review v=1 id=B kind=senior pr=18 round=1 head=1fd7b25ffca7d7fb3f34409955ed633a4d5a8679 base=3a0371afde20ca914cada95b906b0fd758494e91 -->
    # Review B · Senior Engineering Review of [PR #18](https://github.com/jlevy/strif/pull/18)

    **Hold stack #16.** I reproduced four ways `move_file` can overwrite or delete data.
    One directly contradicts the resolution of
    [#13 A3](https://github.com/jlevy/strif/pull/13#discussion_r4921969406). The original
    test covers a writer arriving during the copy.
    A writer arriving at the final rename still loses its file.

    - **Scope** · Round 1 for #18 at `1fd7b25` against `test/focused-coverage-and-docs` at
      `3a0371a`. I reviewed all 13 files in
      [the final diff](https://github.com/jlevy/strif/compare/3a0371afde20ca914cada95b906b0fd758494e91...1fd7b25ffca7d7fb3f34409955ed633a4d5a8679),
      the surrounding implementation, and all 29 findings and replies on #11–#15.
    - **Reviewer** · Codex (GPT-6, session defaults), independent of the implementation.
      Report for the requester and project tracker.
    - **Results** · The original examples or associated checks passed for 22 of the 23 items
      marked fixed. The remaining six items comprise three documented compatibility decisions
      and three open installer defects.
      The findings below include related cases outside the original examples.
    - **Tests** · The project suite passed all 54 tests on macOS with both Python 3.11.15
      and 3.14.7. All 13 independent regression cases below failed on both interpreters.
      Those cases represent ten findings, including parameterized variants.

    ## Findings

    ### B1 · Blocker · A late writer can still lose its file with `keep_backup=False`

    [strif.py:596](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L596-L608)
    and
    [strif.py:634](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L634-L643).
    On POSIX, the fallback checks `lexists` and then calls a replacing `rename`. I forced
    links to report `ENOTSUP` and created a competing file between the two calls.
    The move returned success, overwrote the competing bytes and consumed the source.
    This happened both directly and after an injected `EXDEV`. A directory move also
    replaced a concurrently created empty directory.

    **Fix** · Use an atomic no-replace operation where supported.
    Fail safely when the platform cannot supply that guarantee.
    Keep Windows’ non-replacing rename behavior separate.
    Add the late collision to the existing test for early collisions.

    ### B2 · Blocker · A directory move can remove its own published copy

    [strif.py:813](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L813-L835).
    With `alias` pointing to the source directory, I called
    `move_file(source, alias / "new")`. I simulated a link located on a different volume by
    changing only the parent symlink’s reported device number.
    `lstat` inspects the link itself.
    The copy path therefore staged inside the source, committed there and recursively
    removed the enclosing source.
    The call returned success with both paths gone.
    The copy, rename and deletion were real.

    **Fix** · Before creating parents or staging, reject a real directory’s destination
    inside itself, including through resolved parent aliases.
    Follow the parent for device comparison with `stat`. Preserve no-follow semantics for a
    source symlink.

    ### B3 · Blocker · Rollback can unlink a competing writer’s replacement

    [strif.py:610](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L610-L631).
    After publication, I replaced the destination with another writer’s file and made source
    removal raise `EACCES`. The exception handler checked only that the source still
    existed, then unlinked the other writer’s file.
    Both the regular-file and symlink branches failed.

    **Fix** · Treat successful publication as a commit point.
    If source removal fails, report that partial result and leave the destination alone
    unless removal can be conditional on ownership.
    A second check followed by a separate unlink still leaves a race.

    ### B4 · Blocker · Cross-device cleanup can recursively delete a new source entry

    [strif.py:824](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L824-L835).
    After the staged copy was linked into place, I renamed the original source aside and put
    a new nonempty directory at its old path.
    The final `rmtree_or_file(src_path)` deleted that unrelated directory and returned
    success. The initial source was a regular file.
    The previous layer also cleaned up by pathname.

    **Fix** · Remove only the object actually copied.
    Claim the source under an operation-owned name and verify its identity before
    destructive cleanup, or fail with a recoverable partial move if ownership is uncertain.
    Never change from a file unlink to recursive removal based on a later occupant of the
    name.

    ### B5 · High · A same-device backup can fail after consuming the source

    [strif.py:675](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L675-L698)
    and
    [strif.py:478](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L478-L484).
    A single `EIO` on the final backup rename left the incoming payload at the live path,
    the source missing, the older backup unchanged and the former live data under a random
    `.bak_tmp` or `.old` name.
    I reproduced this with both file and directory destinations.
    A too-long backup suffix also triggered the regular-file case without fault injection.
    The old bytes were recoverable, but the operation raised after committing and the caller
    received no recovery instructions.

    **Fix** · Prepare the backup transaction before consuming the source and restore the old
    names on failure. If restoration fails, surface both errors and identify the surviving
    recovery paths. Update the
    [rollback guarantee](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/README.md#L231-L236)
    to match the actual failure states.

    ### B6 · High · A named pipe can hang a copy indefinitely

    [strif.py:1081](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L1081-L1086).
    With a FIFO and no writer, v3.1.0 raised `shutil.SpecialFileError`. The new POSIX path
    opened the pipe for reading and remained blocked until the test alarm fired.
    The helper also serves backup and cross-device staging.

    **Fix** · Reject FIFOs before the blocking open, including followed links to FIFOs.
    Preserve the regular-file permission and timestamp behavior.
    Add a bounded regression test.

    ### B7 · High · Template validation can allocate a huge sample

    [string_template.py:138](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/string_template.py#L138-L150)
    and
    [string_template.py:204](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/string_template.py#L204-L214).
    Repeated nested integer fields concatenate the sample value `1` into a width.
    With ten repetitions I intercepted a width of `1111111111` just before `format` would
    have materialized the output.
    No gigabyte allocation was performed.
    The saved probe uses seven fields.
    This cost occurs at construction, before the caller supplies an actual width.

    **Fix** · Bound validation work independently of rendered width and precision.
    Check structure without materializing padding, including when expanding nested fields.
    Keep an instrumented test that intercepts large samples.

    ### B8 · Medium · Hard-link aliases leave extra names behind

    [strif.py:665](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L665-L682)
    and
    [strif.py:786](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L786-L799).
    When `target.bak` already hard-linked `target`, moving a new file into place succeeded
    but left a hidden `.bak_tmp`. Renaming two links to the same inode is a no-op on this
    filesystem. With independent hard links for source and destination, the move also
    returned success while leaving the source in place and rotating the backup.

    **Fix** · Define same-inode behavior before starting backup rotation.
    Handle genuine case-only renames separately.
    Ensure the temporary link is gone even if the backup name already points at that inode.

    ### B9 · Medium · Valid dynamic format types are rejected

    [string_template.py:136](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/string_template.py#L136-L150)
    and
    [string_template.py:204](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/string_template.py#L204-L217).
    Python and #15 both render `"{x:.2{kind}}"` as `"42.00"` for `x=42` and `kind="f"` with
    declared types `int` and `str`. #18 rejects the template at construction because none of
    its sample string tokens represents a floating-point presentation type.

    **Fix** · Reject provable structural errors.
    Defer value-dependent validation when a dynamic field controls the presentation type.
    Retain the tests for excessive nesting and a statically incompatible trailing `d`.

    ### B10 · Medium · Reopening the same file defeats the descriptor guard

    [strif.py:1027](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/src/strif/strif.py#L1027-L1034).
    The different-file case in #13 A8 passes.
    Closing the borrowed descriptor and reopening the same path reused the integer for a new
    open file description.
    The inode matched, so context exit closed the caller’s new handle.
    `fstat` then raised `EBADF`.

    **Fix** · Define who owns the raw descriptor and provide an explicit transfer mechanism
    if early close is supported.
    Document the limit of inode comparison and test a second open of the same file.
    The current comment promises protection for every reused descriptor.

    ## Earlier Reviews

    | Review | What I verified at the final head |
    | --- | --- |
    | [#11 at `1a66f92`](https://github.com/jlevy/strif/pull/11#pullrequestreview-6341631638) · [dispositions](https://github.com/jlevy/strif/pull/11#issuecomment-7719175777) | A1–A3 deferred. Both copies of the installer are unchanged. The newer-CLI overwrite, failed version probe and extension recovery issues remain open as `strif-1nu6`, `strif-fbea` and `strif-c1l6`. |
    | [#12 at `6f75209`](https://github.com/jlevy/strif/pull/12#pullrequestreview-6341638584) · [dispositions](https://github.com/jlevy/strif/pull/12#issuecomment-7719177677) | A1, A3 and A4 hold. Both release jobs require a tag push. Stale locks failed without changing bytes. An absolute `UV_PYTHON` worked. A2 was declined. The upgrade notes identify v3.1.0 as the last Python 3.10 version. |
    | [#13 at `8d3b58e`](https://github.com/jlevy/strif/pull/13#pullrequestreview-6341661600) · [dispositions](https://github.com/jlevy/strif/pull/13#issuecomment-7719181879) | A1, A2, A4 and A5 passed the snapshot, failed-rename, overlapping backup and live-destination cases. A3 remains open in substance despite the resolved thread. A7–A12 passed the original permission, descriptor, codec, serialization, nesting and assignment cases. See B7, B9 and B10 for limits. A6 and A13 were declined. |
    | [#14 at `b954833`](https://github.com/jlevy/strif/pull/14#pullrequestreview-6341669571) · [dispositions](https://github.com/jlevy/strif/pull/14#issuecomment-7719192674) | A1 holds. Already converted subclasses retain identity. Mutable buffers produce independent `bytes`. |
    | [#15 at `3a0371a`](https://github.com/jlevy/strif/pull/15#pullrequestreview-6341680545) · [dispositions](https://github.com/jlevy/strif/pull/15#issuecomment-7719193951) | A1–A5 hold. The time test uses distinct whole seconds. Deliberately disabling locking, removing an export and disabling recursive chmod now fail their tests. The eight backup combinations cover final rename failure. A6–A8 add the visibility distinction, digest-length exception and executable examples. B1 and B5 qualify the filesystem guarantees. |

    ## Design and Release Assessment

    The six layers form a contiguous chain.
    The final layer carries the fixes for the lower layers, so landing only the lower layers
    would omit those corrections.
    The main design risk is that publication, backup rotation and cleanup use different
    orders for hard links, other same-device moves and cross-device copies.
    Each branch needs an explicit commit point and a rule for which entries it still owns
    after that point. Focus the next correctness and security review on those transitions,
    with a resource-use review for template validation.

    The
    [upgrade notes](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/README.md#L367-L390)
    document the three declined requests.
    I confirmed different keys for an empty input, a boundary-length input, a long URL and a
    fixed-stat file. Existing keys lack a legacy lookup path.
    I also confirmed that `is_truthy(b"false")` now raises by default.
    These are compatibility changes.
    The
    [release guide](https://github.com/jlevy/strif/blob/1fd7b25ffca7d7fb3f34409955ed633a4d5a8679/docs/publishing.md#L55-L69)
    describes minor releases as backward compatible, so record the exception or revisit the
    version before tagging.

    ## Verification and CI

    - [All 11 checks passed](https://github.com/jlevy/strif/actions/runs/49432443998). The
      [Windows 3.11](https://github.com/jlevy/strif/actions/runs/49432443998/job/152160752204)
      and
      [Windows 3.14](https://github.com/jlevy/strif/actions/runs/49432443998/job/152160752201)
      jobs each reported 52 passes and two expected POSIX skips.
    - `make check` passed on Python 3.14.7. `make verify-package` passed both normally and
      with an absolute Python 3.14 executable.
      With a stale dependency constraint both commands exited 2 and left `uv.lock`
      byte-identical.
    - The released v3.1.0 suite against #18 had 42 passes and one Linux-only skip on macOS.
      All 40 prior exports remain, plus the two conversion helpers.
      A real v3.1.0 pickle restored and formatted successfully.
      The README’s six script blocks parsed and its four interactive examples passed.
      The two temporary-resource examples ran with their working directories redirected to
      scratch.
    - The release conditions were inspected without dispatching a workflow.
      Cross-device failures and concurrency orderings were injected in disposable
      directories. This review made no product changes.

    <details>
    <summary>Independent regression probes (13 POSIX cases)</summary>

    Run these separately with pytest against the reviewed package.
    Each case encodes a safety or compatibility expectation.
    The probes for device boundaries and races deliberately arrange the failure at the
    filesystem operation under review.
    Retarget those injections if the implementation changes.

    ```python
    """Independent review probes for jlevy/strif#18 at 1fd7b25, run separately on POSIX.

    Each test expresses a safety property or compatibility case. Run only on a
    disposable local tree. All test files and injected failures are local to tmp_path.
    """

    import errno
    import os
    import signal
    from pathlib import Path
    from types import SimpleNamespace

    import pytest

    import strif.string_template as template_module
    from strif import StringTemplate, copyfile_atomic, move_file, temp_output_file

    pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX review probes")


    @pytest.mark.parametrize("cross_device", [False, True])
    def test_b1_link_fallback_does_not_replace_a_concurrent_file(tmp_path, monkeypatch, cross_device):
        src, dst = tmp_path / "source", tmp_path / "target"
        src.write_text("incoming")
        rename = os.rename
        raced = False

        def unavailable(a, b, **kwargs):
            if cross_device and a == src:
                raise OSError(errno.EXDEV, "different device")
            raise OSError(errno.ENOTSUP, "hard links unsupported")

        def concurrent_write(a, b, **kwargs):
            nonlocal raced
            if b == dst:
                raced = True
                dst.write_text("concurrent")
            return rename(a, b, **kwargs)

        with monkeypatch.context() as m:
            m.setattr(os, "link", unavailable)
            m.setattr(os, "rename", concurrent_write)
            try:
                move_file(src, dst, keep_backup=False)
            except OSError:
                # Failing safely before trying the unsupported fallback is valid.
                assert src.read_text() == "incoming"
                assert not dst.exists() or dst.read_text() == "concurrent"
                return
        if raced:
            assert dst.read_text() == "concurrent", "racer was overwritten"
            assert src.read_text() == "incoming"
        else:
            assert dst.read_text() == "incoming"


    def test_b2_prevent_move_into_self_through_a_parent_symlink(tmp_path, monkeypatch):
        src, alias = tmp_path / "source", tmp_path / "alias"
        src.mkdir()
        (src / "only-copy").write_text("precious")
        alias.symlink_to(src, target_is_directory=True)
        lstat = os.lstat

        def link_on_another_device(path, *args, **kwargs):
            result = lstat(path, *args, **kwargs)
            if path == alias:
                return SimpleNamespace(
                    st_mode=result.st_mode, st_dev=result.st_dev + 1, st_ino=result.st_ino
                )
            return result

        # Only the symlink's device number differs. Copy, rename and deletion are real.
        with monkeypatch.context() as m:
            m.setattr(os, "lstat", link_on_another_device)
            try:
                move_file(src, alias / "new")
            except (OSError, ValueError):
                pass
        assert (src / "only-copy").is_file(), "source and published copy disappeared"


    @pytest.mark.parametrize("as_link", [False, True])
    def test_b3_failed_source_unlink_does_not_delete_a_competing_entry(tmp_path, monkeypatch, as_link):
        src, dst = tmp_path / "source", tmp_path / "target"
        if as_link:
            src.symlink_to("elsewhere")
        else:
            src.write_text("incoming")
        unlink = os.unlink

        def interrupted_unlink(path, *args, **kwargs):
            if path == src:
                racer = tmp_path / "racer"
                racer.write_text("concurrent")
                os.replace(racer, dst)
                raise PermissionError(errno.EACCES, "cannot remove source")
            return unlink(path, *args, **kwargs)

        with monkeypatch.context() as m:
            m.setattr(os, "unlink", interrupted_unlink)
            with pytest.raises(OSError):
                move_file(src, dst, keep_backup=False)
        assert os.path.lexists(src)
        assert dst.is_file() and dst.read_text() == "concurrent"


    def test_b4_cross_device_cleanup_checks_source_identity(tmp_path, monkeypatch):
        src, dst = tmp_path / "source", tmp_path / "target"
        src.write_text("v1")
        link = os.link

        def substitute_source(a, b, **kwargs):
            if a == src:
                raise OSError(errno.EXDEV, "different device")
            link(a, b, **kwargs)
            src.rename(tmp_path / "moved-by-writer")
            src.mkdir()
            (src / "new-data").write_text("v2")

        with monkeypatch.context() as m:
            m.setattr(os, "link", substitute_source)
            try:
                move_file(src, dst, keep_backup=False)
            except OSError:
                pass
        assert (src / "new-data").is_file(), "cleanup deleted an unrelated tree"


    @pytest.mark.parametrize("directory", [False, True])
    def test_b5_final_backup_error_leaves_inputs_at_known_paths(tmp_path, monkeypatch, directory):
        src, dst, backup = tmp_path / "source", tmp_path / "target", tmp_path / "target.bak"
        src.write_text("new")
        if directory:
            dst.mkdir()
            (dst / "marker").write_text("live")
        else:
            dst.write_text("live")
        backup.write_text("older")
        replace = Path.replace

        def fail_final_backup(self, target):
            if target == backup:
                raise OSError(errno.EIO, "backup publication failed")
            return replace(self, target)

        with monkeypatch.context() as m:
            m.setattr(Path, "replace", fail_final_backup)
            with pytest.raises(OSError):
                move_file(src, dst, backup_suffix=".bak")
        assert src.exists(), list(tmp_path.iterdir())
        assert src.read_text() == "new" and backup.read_text() == "older"
        assert (dst / "marker" if directory else dst).read_text() == "live"


    def test_b6_fifo_copy_fails_without_waiting_for_a_writer(tmp_path):
        src = tmp_path / "pipe"
        os.mkfifo(src)

        def deadline(*_):
            pytest.fail("copy blocked opening a FIFO")

        previous = signal.signal(signal.SIGALRM, deadline)
        try:
            signal.alarm(1)
            with pytest.raises(OSError):
                copyfile_atomic(src, tmp_path / "dest")
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)


    def test_b7_validation_does_not_render_a_large_sample(monkeypatch):
        def intercept(sample, spec):
            # Keep the test small even if future code bypasses this interception.
            assert not spec.isdigit() or int(spec) < 1_000_000, spec
            return ""

        monkeypatch.setattr(template_module, "format", intercept, raising=False)
        try:
            StringTemplate("{x:" + "{w}" * 7 + "}", ["x", ("w", int)])
        except ValueError:
            pass


    def test_b8_hardlinked_backup_leaves_no_private_file(tmp_path):
        src, dst, backup = tmp_path / "source", tmp_path / "target", tmp_path / "target.bak"
        src.write_text("new")
        dst.write_text("live")
        os.link(dst, backup)
        move_file(src, dst, backup_suffix=".bak")
        assert dst.read_text() == "new" and backup.read_text() == "live"
        assert set(tmp_path.iterdir()) == {dst, backup}


    def test_b9_valid_dynamic_presentation_type():
        fmt = "{x:.2{kind}}"
        fields = [("x", int), ("kind", str)]
        assert fmt.format(x=42, kind="f") == "42.00"
        assert StringTemplate(fmt, fields).format(x=42, kind="f") == "42.00"


    def test_b10_reopened_file_has_an_independent_descriptor(tmp_path):
        replacement = None
        try:
            with temp_output_file(dir=tmp_path) as (fd, path):
                os.close(fd)
                replacement = os.open(path, os.O_RDONLY)
                assert replacement == fd
            os.fstat(replacement)
        finally:
            if replacement is not None:
                try:
                    os.close(replacement)
                except OSError:
                    pass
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
created_at: 2026-12-15T00:59:56.573Z
updated_at: 2026-12-15T01:12:05.194Z
started_at: 2026-12-15T01:00:30.837Z
closed_at: 2026-12-15T01:12:05.194Z
close_reason: "Review B published and verified as COMMENTED at https://github.com/jlevy/strif/pull/18#pullrequestreview-6342581541 on 1fd7b25, with ten inline findings and 13 regression cases. Hold stack #16 for B1–B4, including #13 A3. No code, approval or merge changes."
resolution: null
duplicate_of: null
---
Check all 29 lower-layer review dispositions, review PR #18 at its pinned head, reproduce edge cases, and report a merge recommendation without changing the product.
