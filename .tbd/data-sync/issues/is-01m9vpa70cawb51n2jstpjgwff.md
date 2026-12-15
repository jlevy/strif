---
type: is
id: is-01m9vpa70cawb51n2jstpjgwff
title: "Monitor PR #18 and independently verify the next fixes to Review C"
kind: task
status: closed
priority: 1
version: 4
definition:
  text: |
    <!-- tbd:review v=1 id=D kind=follow-up pr=18 round=3 head=d0e7b3a4366470b4123cc860c1c07c1f6b9e05bd base=3a0371afde20ca914cada95b906b0fd758494e91 -->
    **Review D** (follow-up review, round 3) · head `d0e7b3a` · base
    `test/focused-coverage-and-docs` at `3a0371a`\
    Reviewer · Codex (GPT-6, session defaults) · Independent GitHub comment-only review\
    Coverage · All four files in the
    [three fix commits](https://github.com/jlevy/strif/compare/f66888418fe1ed77ca42556a8feb3e567590bd06...d0e7b3a4366470b4123cc860c1c07c1f6b9e05bd)
    and all seven
    [Review C dispositions](https://github.com/jlevy/strif/pull/18#issuecomment-7720936217)\
    Tests run · `make check` and `make verify-package` passed.
    On macOS, each of Python 3.11 and 3.14 passed the 80 project tests, eight Review C
    examples and 15 additional checks targeting the new paths.
    [All 11 CI checks passed](https://github.com/jlevy/strif/actions/runs/49444983321),
    including both Windows jobs after the assertion fix.

    **Hold stack #16.** The exact examples from
    [Review C at `f668884`](https://github.com/jlevy/strif/pull/18#pullrequestreview-6342916483)
    pass. Two file safety issues remain.
    Backup rotation can move an unrelated file if the source path traverses a symlink out of
    the backup. A cross-device move can delete data appended after the copy.

    ## Findings

    The inline comments give proposed fixes.
    The five tests below failed at this head on both Python versions.
    D1 and both variants of D2 also failed at `f668884`. D3 and D4 passed there and
    regressed in this round.

    - **D1 · Blocker** Backup rotation can still move an unrelated file through a symlink
      ([`src/strif/strif.py:1000`](https://github.com/jlevy/strif/blob/d0e7b3a4366470b4123cc860c1c07c1f6b9e05bd/src/strif/strif.py#L1000))
    - **D2 · Blocker** Cross-device cleanup discards data appended after copying
      ([`src/strif/strif.py:678`](https://github.com/jlevy/strif/blob/d0e7b3a4366470b4123cc860c1c07c1f6b9e05bd/src/strif/strif.py#L678))
    - **D3 · High** A valid long filename breaks cleanup after publication
      ([`src/strif/strif.py:667`](https://github.com/jlevy/strif/blob/d0e7b3a4366470b4123cc860c1c07c1f6b9e05bd/src/strif/strif.py#L667))
    - **D4 · Medium** Distinct converted fields make template validation quadratic
      ([`src/strif/string_template.py:320`](https://github.com/jlevy/strif/blob/d0e7b3a4366470b4123cc860c1c07c1f6b9e05bd/src/strif/string_template.py#L320))

    ## Inline findings

    **D1 · Blocker · Backup rotation can still move an unrelated file through a symlink**

    C1 now catches a source inside the backup and an alias pointing into it.
    It misses a path that passes through the backup and follows a link **out**. Make
    `data.bak/link` point to `source/` and `data/link` point to `other/`. Put different
    files named `file` in those directories.
    Calling `move_file('data.bak/link/file', 'data', backup_suffix='.bak')` returned success
    with the bytes from `other/file`, removed `other/file`, and left the requested
    `source/file` untouched.
    No concurrency or injected error is needed.

    Resolving the entire source parent discards the fact that lookup traverses `data.bak`.
    Once rotation changes what that name means, the final replace consumes a different file.

    **Fix** · Check each original source-parent prefix as well as the resolved ancestry
    before rotating a path it traverses.
    Reject the operation before mutation or hold a stable reference to the original parent
    for the move. Cover both directions of traversal through symlinks.

    **D2 · Blocker · Cross-device cleanup discards data appended after copying**

    The C3 manifest protects newly created children and C2 protects replacement inodes.
    Neither detects changes to an existing file.
    I forced `EXDEV`, appended `+new` to the source after copying and immediately before
    publication, and let the real filesystem calls finish.
    `move_file` returned success, the destination contained only `before`, and the only copy
    of `before+new` was deleted.
    Both a single file and a file inside a moved tree failed.
    `_same_source_identity` checks device, inode and type, all unchanged by an append.

    **Fix** · For cross-device copies, carry the copied file’s size and modification time
    along with its identity.
    Check for changes during the copy and again on the claimed entry before removing it.
    Preserve changed data and report a partial move.
    Document the coordination needed for live writers, since metadata alone cannot rule out
    every write. Apply this to both the tree and standalone cleanup paths.

    **D3 · High · A valid long filename breaks cleanup after publication**

    This is a regression from `f668884`. A source directory with a single 255-byte filename
    copied successfully in the forced cross-device case, then cleanup failed with
    `ENAMETOOLONG`. Both trees remained.
    The private sibling appends a random suffix to a name that already fits the filesystem
    limit exactly. In a larger tree cleanup can remove other entries before reporting the
    failure.

    **Fix** · Use a short operation-owned sibling name independent of the original basename,
    or bound it by the encoded component limit with room for the unique suffix.
    Keep collision handling safe.
    Test a valid `PC_NAME_MAX` child and verify that the move removes the original tree.

    **D4 · Medium · Distinct converted fields make template validation quadratic**

    In a valid dynamic specification with adjacent `{fieldN!s}` tokens followed by `d`, each
    field is eligible for alignment and bypasses plain-slot deduplication.
    Each alignment choice rebuilds the entire specification before validation starts.
    On both Python versions, 32, 64 and 128 fields took 2,144, 8,384 and 33,152
    `convert_field` calls.
    At `f668884` those counts were 96, 192 and 384. The first ordinary candidate already
    works.

    **Fix** · Generate candidates lazily and stop on success.
    Also bound work on rejected inputs by grouping equivalent positions or validating the
    known structure without rebuilding a full candidate for each field.
    Add a deterministic operation-count test for repeated distinct converted fields.

    ## Review C verification

    | Finding | What I verified |
    | --- | --- |
    | C1 · Nested restore | **Partial.** Direct descendants and links into the backup are rejected. D1 shows what happens when the source path traverses a link out of it. |
    | C2 · Last-moment source replacement | Confirmed for replacement files, directories and symlinks. I injected the replacement immediately before the new claim step on both the link fallback and the cross-device path. |
    | C3 · New directory children | The added child survives and the caller receives an error. D2 covers new bytes written to a file already in the manifest. |
    | C4 · Concurrent backup replacement | Confirmed for hard-linked and moved backups. The replacement survives and the prior backup remains recoverable. |
    | C5 · Embedded NUL | Confirmed. The invalid name is rejected before creating a parent or entering the native rename. |
    | C6 · Independent dynamic tokens | The original combination of alignment, sign and presentation type now renders correctly. D4 covers the cost of generating alignment candidates. |
    | C7 · Literal width overflow | Confirmed. The overflowing literal is rejected at construction and the earlier bounded-sample checks still pass. |

    ## Test interpretation

    I replayed the 13 original Review B cases as well.
    Ten passed unchanged.
    Three old tests depend on intercepting `link` or `unlink(src)`, which the new native
    rename bypasses. I verified the corresponding B3 and B4 behaviors separately by forcing
    the fallback and cross-device branches and checking that the simulated failures actually
    ran. Those three obsolete hooks are excluded from the findings.

    Keep the new collision, rollback and substitution tests.
    The next correctness pass should check which source every pathname selects after
    rotation and whether the bytes being discarded match the bytes actually copied.
    The lower five layers and their order are unchanged.

    <details>
    <summary>Five independent pytest cases for D1–D4</summary>

    Run these separately against the checkout on a disposable POSIX filesystem.
    D1 uses only real filesystem operations.
    D2 and D3 simulate a cross-device move.
    D2 adds a write at publication time.
    D4 counts conversions to avoid timing-dependent assertions.

    ```python
    """Follow-up checks for strif PR 18. Run in a disposable POSIX checkout."""
    import errno
    import os

    import pytest

    from strif import StringTemplate, move_file


    def test_restore_through_link_out_of_backup(tmp_path):
        live, backup = tmp_path / "data", tmp_path / "data.bak"
        source, other = tmp_path / "source", tmp_path / "other"
        for folder in (live, backup, source, other):
            folder.mkdir()
        (backup / "link").symlink_to(source, target_is_directory=True)
        (live / "link").symlink_to(other, target_is_directory=True)
        (source / "file").write_text("restore me")
        (other / "file").write_text("unrelated")
        try:
            move_file(backup / "link" / "file", live, backup_suffix=".bak")
        except (ValueError, OSError):
            assert (source / "file").read_text() == "restore me"
            assert live.is_dir() and backup.is_dir()
        else:
            assert live.read_text() == "restore me"
        assert (other / "file").read_text() == "unrelated"


    @pytest.mark.parametrize("as_tree", [False, True])
    def test_append_after_copy(tmp_path, monkeypatch, as_tree):
        src, dst = tmp_path / "src", tmp_path / "dst"
        if as_tree:
            src.mkdir()
        log = src / "log" if as_tree else src
        log.write_text("before")
        replace = os.replace
        writes = []

        def publish(a, b, *args, **kwargs):
            if a == src and b == dst:
                raise OSError(errno.EXDEV, "simulate another volume")
            if b == dst and a != src:
                with log.open("a") as out:
                    out.write("+new")
                writes.append(True)
            return replace(a, b, *args, **kwargs)

        monkeypatch.setattr(os, "replace", publish)
        try:
            move_file(src, dst)
        except OSError:
            pass
        assert writes
        assert any(p.is_file() and p.read_text() == "before+new" for p in tmp_path.rglob("*"))


    def test_max_component_in_moved_tree(tmp_path, monkeypatch):
        src, dst = tmp_path / "src", tmp_path / "dst"
        src.mkdir()
        name = "a" * os.pathconf(src, "PC_NAME_MAX")
        (src / name).write_text("data")
        replace = os.replace

        def exdev(a, b, *args, **kwargs):
            if a == src and b == dst:
                raise OSError(errno.EXDEV, "simulate another volume")
            return replace(a, b, *args, **kwargs)

        monkeypatch.setattr(os, "replace", exdev)
        move_file(src, dst)
        assert not src.exists() and (dst / name).read_text() == "data"


    def test_validation_work_is_bounded_per_field(monkeypatch):
        from strif.string_template import _FORMATTER

        convert = _FORMATTER.convert_field
        counts = []

        def count(value, conversion):
            counts[-1] += 1
            return convert(value, conversion)

        monkeypatch.setattr(_FORMATTER, "convert_field", count)
        for n in (32, 64):
            names = [f"field{i}" for i in range(n)]
            fmt = "{x:" + "".join("{" + name + "!s}" for name in names) + "d}"
            counts.append(0)
            t = StringTemplate(fmt, [("x", int), *names])
            assert t.format(x=42, **dict.fromkeys(names, "")) == "42"
        assert counts[1] <= 3 * counts[0], counts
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
created_at: 2026-12-15T01:50:44.746Z
updated_at: 2026-12-15T02:25:08.479Z
started_at: 2026-12-15T01:50:53.926Z
closed_at: 2026-12-15T02:25:08.478Z
close_reason: Monitored through the next agent’s changes and the Windows correction. Verified comment-only Review D on d0e7b3a at https://github.com/jlevy/strif/pull/18#pullrequestreview-6343256244. All 11 CI checks green, 80 project and 23 focused cases passed on each local Python. Five additional cases failed. Two blockers, one high, one medium. Hold the stack.
resolution: null
duplicate_of: null
---
Watch for the next update after f668884, check all seven findings, run the regression cases and the project checks, and report a follow-up review without changing the product.
