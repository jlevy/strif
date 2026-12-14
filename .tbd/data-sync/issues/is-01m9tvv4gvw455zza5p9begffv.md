---
type: is
id: is-01m9tvv4gvw455zza5p9begffv
title: Senior technical engineering review of strif v3.1.0
kind: task
status: closed
priority: 2
version: 2
definition:
  text: |
    # Senior Technical Engineering Review: `jlevy/strif`

    **Target:** `origin/master` @ `f66ba7e` (`v3.1.0`), checked out on `review/engineering-audit`  
    **Date:** 2026-12-14  
    **Codebase size:** 1,119 LOC across 5 modules in `src/strif/` (40 public symbols in `__all__`), 446 LOC across 7 test files  
    **Baseline checks (macOS, Python 3.14.7, `ruff 0.15.14`, `basedpyright 1.39.5`):**
    - `devtools/lint.py`: passed (0 basedpyright errors; `ruff` warns removed rule `UP038` has no effect; **CI runs fix-mode lint**)
    - `pytest -v`: 43 collected — **42 passed, 1 skipped** (`test_temp_output_file_no_fd_leak` skipped on macOS), with `pluggy 1.5.0` emitting Python 3.14 `SyntaxWarning` (`return` in `finally`)
    - `python -W default -c "import strif"`: emits `ResourceWarning: unclosed file <_io.BufferedWriter name='/dev/null'>`
    - OSV dependency scan (`uv.lock`, 18 packages): **0 known CVEs**

    **Verdict:** Request fixes across correctness, security, filesystem semantics, CI/release gates, tests, and tooling before cutting the next release. All runtime findings below were empirically reproduced against `.venv/bin/python` (Python 3.14.7).

    ---

    ## Executive Summary & Design Assessment

    `strif`'s core design is sound: a small, zero-dependency stdlib complement with crisp, low-ceremony primitives (`atomic_output_file`, `AtomicVar`, `Hash`, base36 IDs, `StringTemplate`, `replace_multiple`). No fundamental architectural rewrite is warranted.

    The defects fall into five concrete groups:
    1. **Broken quality & release gates (`F1`–`F2`):** CI executes fix-mode linting (`--fix`, `--write-changes`), runs on Linux only despite claiming `OS Independent`, never smoke-tests packaged wheels/sdists, and `publish.yml` combines unlocked `uv sync`, test execution, dependency cache restoration, PyPI OIDC publishing, and GitHub Release write authority in one unguarded job.
    2. **Real data-displacement, corruption, and security bugs (`F3`–`F11`):** `move_file` displaces `dest_path` before checking `src_path` exists; `insert_multiple`/`replace_multiple` duplicate text on mixed negative offsets or `start > end`; `StringTemplate` permits attribute/item traversal (`{obj.__init__.__globals__[...]}`) and contradicts its `strict` docstring; `chmod_native` lacks `--` option termination; `atomic_output_file`, `rmtree_or_file`, `move_to_backup`, and `copy_to_backup` mishandle symlinks, broken symlinks, and dir↔file replacements; `temp_output_file` leaks its OS file descriptor on exceptions.
    3. **Identifier, formatting, concurrency, and metadata bugs (`F12`–`F18`):** `new_timestamped_uid` appends `0000` from `+00:00` (10 digits instead of 6) and drops `Z-` + microseconds at `microsecond == 0`; `AtomicVar` leaves `is_immutable` stale after `.set()` and releases its lock before `__str__`/`__repr__`/`__bool__` (reproduced torn read); `copyfile_atomic` loses nanosecond `mtime` precision (breaking `file_mtime_hash` parity) and drops file mode bits; `clean_alphanum_hash` overflows `max_length` by 1; `DEV_NULL` leaks an FD on import.
    4. **Tooling & `tbd` drift (`T1`–`T2`):** Repo `tbd` setup is at `v0.1.28` / `f03` (local CLI is latest `0.14.0` / `f08`, with 3 retired docs and unpinned `npm install -g get-tbd` in `.claude/scripts/tbd-session.sh`); `simple-modern-uv` template is at `v0.2.25` vs `v0.5.0`+ (`uv.toml`, locked build deps, verify-mode `lint.py --check`, `tmp_path_retention_policy = "failed"`, `pluggy 1.7.0`).
    5. **Test & documentation gaps (`Q1`, `D1`–`D4`):** 17 of 40 public symbols have zero direct tests; no test injects failure before commit against an existing destination; several docstrings and `README.md`/`docs/*` sections contradict actual behavior.

    ---

    ## Prioritized Findings

    ### Blockers

    | ID | Area | Location | Defect & Reproduced Failure Path | Bounded Fix |
    | --- | --- | --- | --- | --- |
    | **F1** | CI Gate | [ci.yml](file:///Users/levy/wrk/github/strif/.github/workflows/ci.yml#L59-L60), [lint.py](file:///Users/levy/wrk/github/strif/devtools/lint.py#L19-L21) | CI runs fix-mode `codespell --write-changes`, `ruff check --fix`, and `ruff format`, rewriting broken commits in-place and exiting 0. `DOC_PATHS` also omits `docs/`. | Add `--check` verify mode to `devtools/lint.py` (aligned with `simple-modern-uv` v0.5.0), include `docs/`, add `make lint-check`, and call `--check` in CI. |
    | **F2** | Release Security | [publish.yml](file:///Users/levy/wrk/github/strif/.github/workflows/publish.yml#L11-L58) | Single job holds both `id-token: write` and `contents: write` while running unlocked `uv sync`, tests, `enable-cache: true` (poisonable release cache), and unguarded `workflow_dispatch` (can build/publish a `.dev` artifact off `master`). | Set workflow `permissions: {contents: read}`; split into read-only `build-and-verify` (`enable-cache: false`, `persist-credentials: false`, `uv sync --locked --all-extras --all-groups`, `uv build --no-build-isolation`, clean-venv wheel smoke test) → `publish-pypi` (`id-token: write`, protected environment) → release step (if tag-triggered); gate `workflow_dispatch` to rehearsal only; add `concurrency` (`cancel-in-progress: false`, `queue: max`) and `timeout-minutes`. |
    | **F3** | Data Displacement | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L464-L480) | `move_file(missing, existing, keep_backup=True)` moves `existing` to a timestamped `.bak` before failing with `FileNotFoundError`, leaving `existing` missing. `move_file(same, same, keep_backup=True)` likewise displaces `same` then crashes. Passing `str` crashes with `AttributeError`. Cross-device `shutil.move` writes non-atomically. | Accept `str \| Path`; verify `os.path.lexists(src_path)` first and no-op if `samefile`; check `os.path.lexists(dest_path)`; handle cross-device move via `copyfile_atomic` + `unlink` (or `copytree_atomic` + `rmtree_or_file`). |
    | **F4** | String Corruption | [string_replace.py](file:///Users/levy/wrk/github/strif/src/strif/string_replace.py#L13-L48) | `insert_multiple("hello", [Insertion(0, "A"), Insertion(-1, "B")])` returns `'hellBAhello'` (duplicates string). `replace_multiple("abcdef", [Replacement(5, 2, "X")])` returns `'abcdeXcdef'`; negative `end` bypasses overlap check; sorting only by `start` makes `[(2,4,"B"), (2,2,"A")]` order-dependent. | Normalize negative offsets against `len(text)` (clamped to `[0, len(text)]`) before sorting in `insert_multiple`. In `replace_multiple`, reject negative bounds and `start > end` with `ValueError`, and sort by `(start, end)`. |
    | **F5** | Security / Validation | [string_template.py](file:///Users/levy/wrk/github/strif/src/strif/string_template.py#L31-L74) | `StringTemplate` validates only by calling `template.format(**{k: (t or str)(123)})`: allows attribute/item traversal (`"{acct.__init__.__globals__[SECRET]}"` leaked `'super-secret-42'`), crashes with uncaught `IndexError`/`AttributeError`/`TypeError` on `"{}"`, `"{0}"`, `datetime`, `Path`, accepts `bool` for `int`, and `strict` docstring (line 32: missing template fields) contradicts `format()` (line 62: unexpected kwargs). | Parse `template` (and nested format specs) with `string.Formatter().parse()`; require every field name to be an exact plain identifier in `allowed_fields` (rejecting `.`, `[`, `]`, positional fields with `ValueError`); avoid calling `typ(123)` on arbitrary types; reject `bool` when `expected_type is int`; freeze `allowed_fields` as `tuple`, cache `_field_types`, sort `unexpected_keys`, and align `strict` docstring. |
    | **F6** | Filesystem / Symlinks | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L545-L566), [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L417-L420), [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L714-L718) | `atomic_output_file` uses `os.path.isdir(dest_path)` (follows symlinks): symlink-to-dir raises `FileExistsError` (`force=False`) or `OSError: Cannot call rmtree on a symbolic link` (`force=True`), leaving `.partial` orphaned. Dir-over-file fails with `NotADirectoryError` even when `force=True`. `_prepare_for_backup` fails with `NotADirectoryError` when backing up a dir onto an existing regular file. `copytree_atomic` lacks `force` and orphans `.partial` on existing dest dir. | Check `dest_path.is_dir() and not dest_path.is_symlink()`; support `force=True` for dir-over-file; clean up `tmp_path` on internal commit failure (preserving `.partial` on caller-body exception); remove any existing file/link/dir in `_prepare_for_backup`; reject empty/`..` `dest_path.name`; add `force: bool = False` to `copytree_atomic`; document `force=True` dir-replacement visibility gap. |

    ### High

    | ID | Area | Location | Defect & Reproduced Failure Path | Bounded Fix |
    | --- | --- | --- | --- | --- |
    | **F7** | Security / Subprocess | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L739-L751) | `chmod_native` omits `--` before `mode_expression` and `path`. Reproduced on macOS: `chmod_native(f, "-N")` executes BSD `-N` (strips ACLs). On GNU/Linux, leading-`-` paths or `--reference=...` are parsed as flags. Raises `FileNotFoundError` on Windows. | Pass `["chmod", *(["-R"] if recursive else []), "--", mode_expression, str(path)]`; raise `NotImplementedError` when `os.name != "posix"`. |
    | **F8** | Timestamp ID Bug | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L109-L117) | `new_timestamped_uid` regex turns `+00:00` into `0000`, producing `'20261214T174328Z-9680990000-...'` (10 digits instead of documented 6). At `microsecond == 0`, `.isoformat()` omits `.`, producing `'20261214T1735060000-...'` (drops `Z-` and microseconds). | Use `now = datetime.now(timezone.utc); return f"{now:%Y%m%dT%H%M%SZ}-{now.microsecond:06d}-{new_uid(bits)}"`. |
    | **F9** | Broken Symlinks | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L440), [455](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L455), [474](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L474), [553](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L553), [731](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L731) | 6 sites use `exists()` instead of `os.path.lexists()`: `rmtree_or_file(broken, ignore_errors=True)` leaves broken symlinks undeleted; `move_to_backup` skips them; `move_file(..., keep_backup=False)` silently overwrites them; `atomic_output_file` rejects a dangling symlink written at `tmp_path`. | Replace `exists()` with `os.path.lexists()` across all 6 sites. |
    | **F10** | Error Handling | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L735-L736) | `rmtree_or_file(file_in_ro_dir, ignore_errors=True)` raises `PermissionError` because `os.unlink(path)` is not guarded. | Catch `OSError` around `os.unlink(path)` when `ignore_errors=True`. |
    | **F11** | Resource Leak | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L624-L642) | `temp_output_file` closes `fd` inside `clean()`, which is skipped on exception when `always_clean=False` (the default), leaking an open OS FD. | Close `fd` unconditionally in `finally:` (swallowing `OSError` if already closed); gate only path deletion on normal exit or `always_clean=True`; document `always_clean` in `temp_output_file`/`temp_output_dir`. |
    | **F12** | Backup Contract | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L411-L462) | `move_to_backup`/`copy_to_backup` docstring (line 433) promises `backup_suffix=None` is a no-op, but raises `ValueError`. `copy_to_backup` wipes existing `.bak` *before* copying, destroying the old backup if the copy fails. Return value is `None`, hiding generated timestamped backup paths. | Type `backup_suffix: str \| None = DEFAULT_BACKUP_SUFFIX`, return `None` if `None`; return `Path \| None` (backup path); in `copy_to_backup`, stage atomically via `copytree_atomic`/`copyfile_atomic(..., force=True)` instead of pre-deleting old `.bak`. |
    | **F13** | Concurrency | [atomic_var.py](file:///Users/levy/wrk/github/strif/src/strif/atomic_var.py#L83-L91), [145-174](file:///Users/levy/wrk/github/strif/src/strif/atomic_var.py#L145-L174) | `AtomicVar(None)` sets `is_immutable=True` and never updates it on `.set(mutable)` — breaks its own `lazy_var` docstring example. `__str__`/`__repr__`/`__bool__` release `self.lock` before formatting — reproduced torn read `'(16,-17)'` on a zero-sum mutable invariant. `update()` ignores `None` returns. | Store explicit `is_immutable` override (`bool \| None`) and evaluate `value_is_immutable(self._value)` inside `with self.lock:` in `updates()`; hold `self.lock` across `bool`/`repr`/`str` formatting; document `update()`'s `None`-return convention clearly. |
    | **F14** | CI Coverage & Supply Chain | [ci.yml](file:///Users/levy/wrk/github/strif/.github/workflows/ci.yml#L14-L63), [pyproject.toml](file:///Users/levy/wrk/github/strif/pyproject.toml#L66) | Linux-only CI (`strif-dzxb`), unlocked `uv sync`, missing `persist-credentials: false`, `concurrency`, `timeout-minutes`, `uv.toml` 14-day cool-off, pinned `[build-system]`, and clean-venv wheel/sdist smoke test; monolith job runs lint 5×. | Split `ci.yml` into `lint` (verify-only), `test` (Linux/macOS/Windows matrix), and `package` (build + clean-venv smoke test + sdist hygiene check); adopt `uv.toml`, `--locked`, pinned `[dependency-groups] build`, `persist-credentials: false`, PR-only `concurrency`, and `timeout-minutes`. |

    ### Medium

    | ID | Area | Location | Defect & Reproduced Failure Path | Bounded Fix |
    | --- | --- | --- | --- | --- |
    | **F15** | Metadata / Permissions | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L569-L600), [682-723](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L682-L723) | `copyfile_atomic` loses 73ns of mtime precision via float `st_mtime` (breaking `file_mtime_hash(src) == file_mtime_hash(dst)`), clobbers `atime`, and drops `0o755` executable bits to `0o644`. `copytree_atomic` ignores `symlinks=True` for top-level symlinks. `atomic_write_*` resets existing `0o600` file modes to process umask without documenting it. | Use `shutil.copystat(source_path, tmp_path)` (preserves mode and ns `atime`/`mtime`) in `copyfile_atomic`; honor `symlinks=True` on top-level symlinks in `copytree_atomic`; explicitly document mode behavior in `atomic_output_file` and optionally support preserving mode / `mode` parameter in `atomic_write_*`. |
    | **F16** | Boundary Validation | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L98-L186) | `clean_alphanum_hash("a"*100, 64)` returns len **65** (forgets `_` separator; affects `file_mtime_hash` too); `max_hash_len=0` ignored; `base36_encode(-1)` returns `""`; `new_uid(-10)` returns `""` and `new_uid(0)` returns 1 char. | Subtract `1` for `"_"` in `clean_alphanum_hash`; check `max_hash_len is not None` and validate `> 0`; raise `ValueError` for `base36_encode(n < 0)` and `new_uid(bits <= 0)`. |
    | **F17** | Formatting & `is_truthy` | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L257-L394) | `abbrev_list` does not forward custom `indicator` to `abbrev_str`; negative `max_len`/`max_items` slice backward; `quote_if_needed(0, quote=shlex.quote)` returns `"''"` and ignores `to_str` on falsy non-strings; `is_quotable("")` is `False`; `is_truthy(b"false")` returns `True` (matched by `Sized`), and `Decimal(0)`/`Fraction(0)`/`complex(0)` raise `ValueError`. | Forward `indicator` in `abbrev_list`; validate non-negative bounds; check `isinstance(arg, (str, Path))` before emptiness in `quote_if_needed` and return `True` for `is_quotable("")`; exclude `bytes`/`bytearray` from `Sized` in `is_truthy`, support `numbers.Number` (excluding `bool`), preserve raw value in `ValueError`. |
    | **F18** | Import Resource Leak | [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L59-L60) | `DEV_NULL = open(os.devnull, "wb")` opens an unclosed FD on every `import strif`, emitting `ResourceWarning` under `-W default`. | Register `atexit.register(DEV_NULL.close)` to fix the leak cleanly while keeping v3.x compatibility (or deprecate/remove in a major release). |
    | **F19** | Typing & Exports | [__init__.py](file:///Users/levy/wrk/github/strif/src/strif/__init__.py#L3-L59), [string_replace.py](file:///Users/levy/wrk/github/strif/src/strif/string_replace.py#L13-L33), [strif.py](file:///Users/levy/wrk/github/strif/src/strif/strif.py#L274), [atomic_var.py](file:///Users/levy/wrk/github/strif/src/strif/atomic_var.py#L146) | `__init__.py` uses relative star imports (`from .strif import *  # noqa: F403, E402`), violating `python-rules` and costing ~4.0s of `basedpyright`'s 9.6s check. `insert_multiple`/`replace_multiple` annotations reject documented plain tuples (`basedpyright` errors); `abbrev_list` takes invariant `list[Any]`; 10 public functions lack return types; 3 modules omit `from __future__ import annotations`. | Replace star imports with explicit absolute imports in `__init__.py`; widen signatures to `Iterable[Insertion \| tuple[int, str]]`, `Iterable[Replacement \| tuple[int, int, str]]`, `Sequence[Any]`; add `from __future__ import annotations` and explicit return types (`-> None`, `-> Iterator[T]`); re-enable `E402` and `reportUnreachable` in `pyproject.toml`. |
    | **F20** | Pytest & Ruff Config | [pyproject.toml](file:///Users/levy/wrk/github/strif/pyproject.toml#L113), [167-176](file:///Users/levy/wrk/github/strif/pyproject.toml#L167-L176) | Missing `tmp_path_retention_policy = "failed"` (required by `python-rules`); removed Ruff rule `UP038` triggers a warning on every run; `sdist` exclude list misses `.agents`, `.codex`, `AGENTS.md`, `CLAUDE.md`. | Add `tmp_path_retention_policy = "failed"`; remove `UP038`; expand `sdist.exclude`. |

    ### Low

    - **F21 (`src/strif/strif.py` minor polish):** Normalize `Hash.algorithm` via `hasher.name`; use 64 KiB chunks (or `hashlib.file_digest` if `>=3.11`) in `hash_file`; precompile `_QUOTABLE_RE` in `is_quotable` and module `frozenset`s in `is_truthy`; extract named constants (`_BASE36_CHARS`, `_HASH_CHUNK_SIZE`, etc.); drop redundant `if parent:` in `make_parent_dirs` and Python <3.3 `getattr(stat, "st_mtime_ns", ...)` fallback; document naive-datetime local-TZ behavior in `format_iso_timestamp`; remove stale TODO comments (`strif.py:482,729`) and decorated comment dividers; use `sys.exit(main())` in `devtools/lint.py`.

    ---

    ## Tooling, Template & `tbd` Upgrade Summary

    - **`T1` — `tbd` repo upgrade (`v0.1.28 / f03` → `v0.14.0 / f08`):** Local `tbd` CLI is already at the latest `0.14.0` (`2026-12-09`). Running `tbd setup --auto` migrates `.tbd/config.yml` (`f03 → f08`, `git-common-dir-v1`), removes 3 retired doc entries, fixes the unpinned `npm install -g get-tbd` in `.claude/scripts/tbd-session.sh`, and installs `AGENTS.md`, `.agents/`, `.claude/agents/`, and `.codex/` surfaces. Note: `origin/tbd-sync` already holds 18 beads (14 closed from `v3.1.0`, open `strif-dzxb` for macOS/Windows CI, and an unrelated open file-locking epic `strif-51o3` with 3 children that we will preserve untouched).
    - **`T2` — `simple-modern-uv` upgrade (`v0.2.25` → `v0.5.0` + `fafd808`):** Brings `uv.toml` (`exclude-newer = "14 days"` — adapt `required-version` from `<0.13` to `>=0.13.0,<0.14` or `>=0.12.0,<0.14` to match local `uv 0.13.9`), `AGENTS.md` + `CLAUDE.md`, locked `[dependency-groups] build` (`hatchling`, `uv-dynamic-versioning`) with `uv build --no-build-isolation`, `devtools/lint.py --check` + `Makefile` `lint-check`, `extend-exclude = ["*.md"]` for Ruff 0.16+, `tmp_path_retention_policy = "failed"`, `actions/checkout@v7.0.1` (`persist-credentials: false`), `astral-sh/setup-uv@v10.4.0` (`uv 0.13.9`/`0.13.10`), and eligible dev-dep upgrades (>14d cool-off): `pytest 9.2.0`, `ruff 0.17.6`, `codespell 2.4.3`, `basedpyright 1.40.2`, `pluggy 1.7.0` (fixes Python 3.14 `SyntaxWarning`).

    ---

    ## PR #10 Review (`ensure_str` / `ensure_bytes`, Closes #6)

    **Recommendation:** **Incorporate with minor polish.** Clean, zero-dependency, idiomatic fit alongside `lenb()`; `@sirohikartik` has `maintainer_can_modify: true` on `425fdf1`.

    - **P1 [High]:** Fork CI run `41071389494` timed out awaiting approval (0 jobs ran); must run full lint + multi-Python test matrix.
    - **P2 [Medium]:** Error message says `"Expected str or bytes-like object, got memoryview"` while rejecting `memoryview` (which *is* a bytes-like object in Python). Add `memoryview` support (`s.tobytes().decode(encoding, errors)` / `bytes(s)`) and list exact accepted types in the `TypeError`.
    - **P3 [Medium]:** `test_ensure_bytes` asserts `ensure_bytes(bytearray(b"hello")) == b"hello"`, which passes even if a mutable `bytearray` is returned (`bytearray == bytes` is `True`). Assert `type(res) is bytes` and post-mutation independence.
    - **P4–P6 [Low]:** Test default `errors="strict"` (without passing it explicitly), exact `"\ufffd\ufffd"` replacement, `ensure_bytes` `errors="replace"`, and `Path("foo")` raising `TypeError`; tighten docstrings with backticks + pass-through note, rationale on `# pyright: ignore`, and accurate README grouping/description.

    ---

    ## Focused Zero-Bloat Test & Documentation Plan

    - **Q1 — Test Suite Restructuring (`general-testing-rules.md`, `python-rules.md`, `filesystem-rules.md`):**
      - Import strictly from public `strif` across all test modules (currently 3 modules import internal submodules).
      - Replace Linux-only skipped `/proc/self/fd` test with a 3-line portable `os.fstat(fd)` `EBADF` check (eliminating the silent skip on macOS/Windows).
      - Replace formula-mirroring `len(new_uid(32)) == int(32/5.16)+1` with entropy contract `36 ** len(uid) >= 2 ** bits`; bound `Thread.join(timeout=10)`; replace manual `try/except/AssertionError` with `pytest.raises`; remove redundant assertion messages; consolidate 5 tiny `is_truthy` tests into `tests/test_formatting.py` and fold vacuous `NamedTuple` test into `test_string_replace.py`.
      - Add focused coverage for all 17 previously untested public symbols plus commit-boundary failure injection (verifying an *existing* destination retains original bytes on pre-commit or commit failure), symlink/broken-symlink cases, `chmod_native` option-injection regression, and `StringTemplate` traversal regressions.
    - **D1–D4 — Documentation Accuracy:**
      - Fix `docs/publishing.md` (`origin/main` → `origin/master`, template placeholders `OWNER`/`PROJECT`, typo `"already exits"`, H1 heading, recovery steps).
      - Fix `README.md` (`tmp_path` format `out.txtXXXXX.partial`, modern `int | None` / `list[Any]` signatures, add `force`, `.base64`, `ensure_str`/`ensure_bytes` & missing exported functions, remove stale *"We don't have comprehensive tests currently"* and `poetry` blurb, fix typos/indent).
      - Fix in-code docstrings (`Hash` `"foo"` examples showing `"Hello, World!"` digest, `quote_if_needed("~/my/path/file.txt")`, `move_to_backup` `backup_suffix=None`, `StringTemplate.strict`).
      - Fix `docs/development.md` (remove broken `uv tool install --editable .` and `uv add pkg@latest`, add `make lint-check`) and `docs/installation.md` (`"For macOS, if you prefer brew"`, H1 heading).

    ---

    ## Confirmed False Positives

    - `atomic_output_file(symlink_to_dir, force=True)` does **not** recursively delete the symlink's target directory (`shutil.rmtree` refuses symlinks; still fails to replace the symlink, tracked in `F6`).
    - `backup_suffix` path-separator traversal (`"/../x"`) is already rejected by `Path.with_name()`.
    - `atomic_output_file(os.devnull)` and `make_parent_dirs("/")` / `""` / `"foo.txt"` are sound.
    - `new_uid(bits)` satisfies `36 ** len >= 2 ** bits` for all positive `bits`.
    - `single_line` matches `" ".join(text.split())` across Unicode whitespace.
    - `Hash.base36` variable length on leading zero bytes cannot collide fixed-width digests of the same algorithm.

    ---

    ## Proposed Bead Hierarchy & Stacked PR Plan

    One parent epic in `tbd` (`strif` v3.2 engineering audit, tooling upgrade, and test overhaul), reusing existing open bead `strif-dzxb` (macOS/Windows CI) and leaving unrelated epic `strif-51o3` (file locking) untouched.

    ```mermaid
    flowchart LR
      PR1["PR 1: tbd upgrade<br/>(v0.1.28/f03 → v0.14.0/f08 + AGENTS.md)"]
      PR2["PR 2: simple-modern-uv v0.5.0+<br/>(uv.toml, verify lint, multi-OS CI, publish.yml)"]
      PR3["PR 3: Core fixes & security<br/>(F3–F13, F15–F21 + regression tests)"]
      PR4["PR 4: PR #10 incorporation<br/>(ensure_str / ensure_bytes + polish)"]
      PR5["PR 5: Focused test suite & docs<br/>(all 40+ symbols, zero bloat, README/docs)"]
      PR1 --> PR2 --> PR3 --> PR4 --> PR5
    ```

    1. **PR 1 (`chore/tbd-upgrade`):** Repo `tbd` upgrade (`f03 → f08`), `AGENTS.md` (with confirmed policy grants), refreshed agent hooks/skills, expanded `sdist` excludes.
    2. **PR 2 (`chore/tooling-ci-upgrade`):** `simple-modern-uv` v0.5.0+ update, `uv.toml`, locked build/dev deps (`pluggy 1.7.0`, `ruff 0.17.6`, `pytest 9.2.0`, `basedpyright 1.40.2`), `devtools/lint.py --check`, `tmp_path_retention_policy = "failed"`, split multi-OS `ci.yml` (`strif-dzxb`) + packaged-artifact smoke test, hardened isolated `publish.yml`.
    3. **PR 3 (`fix/core-correctness-security`):** All verified library correctness, filesystem, security, concurrency, and typing fixes (`F3`–`F13`, `F15`–`F21`) with direct regression tests.
    4. **PR 4 (`feat/ensure-str-bytes`):** Incorporate PR #10 (`ensure_str` / `ensure_bytes`, closes #6) with `@sirohikartik` attribution + `memoryview` / test / docstring polish *(or push directly to PR #10 if preferred)*.
    5. **PR 5 (`test/focused-coverage-and-docs`):** Concise, structured test suite covering all public symbols and commit-boundary fault injection + full `README.md` / `docs/*.md` accuracy pass.

    After `strif` merges and cuts its release, we will mirror the `tbd` setup, `simple-modern-uv` v0.5.0+ tooling upgrade, senior review, and focused test pass in `../prettyfmt` on top of the new `strif` release.

    <!-- This document follows common-doc-guidelines.md.
    See github.com/jlevy/practical-prose and review guidelines before editing.
    -->
  source: inline
labels: []
dependencies: []
parent_id: is-01m9tvv45xxs6z0y8f8rays90d
review: null
created_at: 2026-12-14T18:08:07.706Z
updated_at: 2026-12-14T18:08:11.935Z
closed_at: 2026-12-14T18:08:11.935Z
close_reason: "Completed comprehensive review with verified reproductions across correctness, security, tooling, tests, docs, and PR #10"
resolution: null
duplicate_of: null
---
