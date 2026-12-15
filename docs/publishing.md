# Publishing Releases

This is how to publish `strif` to [**PyPI**](https://pypi.org/) from GitHub Actions,
built on the [**simple-modern-uv**](https://github.com/jlevy/simple-modern-uv) template.

Thanks to
[the dynamic versioning plugin](https://github.com/ninoseki/uv-dynamic-versioning/) and
[`.github/workflows/publish.yml`](../.github/workflows/publish.yml), pushing a `vX.Y.Z`
tag triggers an isolated release build, validates the wheel and sdist, publishes those
exact bytes to PyPI via OIDC trusted publishing, and creates the matching GitHub Release.

## First-Time Setup

1. **Get a PyPI account** at [pypi.org](https://pypi.org/) and sign in.

2. **Authorize** the repository to publish to PyPI:

   - Go to [PyPI publishing settings](https://pypi.org/manage/account/publishing/).
   - Register `jlevy/strif` under “Trusted Publisher Management” with workflow name
     `publish.yml` (leave the environment name blank unless a matching GitHub Actions
     environment is also configured in `publish.yml`).

3. **Create a release** by pushing a `vX.Y.Z` tag (see below).

## Publishing Subsequent Releases

### Pre-Release Checklist

1. **Cut the release from an up-to-date `master`:**

   ```shell
   git checkout master
   git pull origin master
   git status  # confirm a clean working tree
   ```

2. **Verify all changes are committed and pushed:**

   ```shell
   git log origin/master..HEAD  # should be empty if pushed
   ```

3. **Run check-only verification and package rehearsal locally:**

   ```shell
   make check
   make verify-package
   ```

   You can also rehearse the exact remote build-and-verify job without publishing by
   running `publish.yml` via `workflow_dispatch` on `master`.

4. **Confirm CI is passing on `master`:**

   ```shell
   gh run list --branch master --limit 3
   ```

5. **Determine the new version number:**

   ```shell
   gh release list --limit 1
   ```

   Use [semantic versioning](https://semver.org/) by default:

   - **Patch** (e.g., `v3.1.0` → `v3.1.1`): Bug fixes, minor changes
   - **Minor** (e.g., `v3.1.0` → `v3.2.0`): New features, backward-compatible
   - **Major** (e.g., `v3.2.0` → `v4.0.0`): Breaking changes

   Documented exception: `v3.2.0` remains a minor release despite dropping end-of-life
   Python 3.10 and shipping stricter validation and cache-key bug fixes; see the
   [v3.2.0 release notes](https://github.com/jlevy/strif/releases/tag/v3.2.0). Any release
   with behavioral or breaking changes (including documented exceptions) requires curated
   release notes with an upgrade and breaking-changes summary in step 8.

### Create the Release

6. **Tag and push:**

   ```shell
   NEW_TAG="vX.Y.Z"  # Replace with actual version
   git tag "${NEW_TAG}"
   git push origin "${NEW_TAG}"
   ```

   This triggers `.github/workflows/publish.yml`, which runs three isolated jobs:

   - **`build-and-verify`** (`contents: read`, no shared cache): verifies on `v*` tag
     pushes that the tagged commit is an ancestor of `master`, runs locked sync,
     check-only lint, `pytest`, `uv build --no-build-isolation` against the synced venv
     interpreter, and `devtools/verify_package.py` (verifying tag-to-wheel version match,
     sdist hygiene, and clean-venv import).
   - **`publish-pypi`** (`id-token: write`): promotes those exact verified bytes to PyPI
     via OIDC trusted publishing.
   - **`github-release`** (`contents: write`): creates the GitHub Release attaching the
     verified wheel and sdist with auto-generated release notes.

7. **Watch the workflow:**

   ```shell
   gh run list --workflow=publish.yml --limit 1
   gh run watch
   ```

8. **Curate the release notes:**

   Required whenever a release includes behavioral changes, breaking changes, or upgrade
   notes (including `v3.2.0`); optional only for pure patch releases with no user-facing
   behavioral changes. Author the notes in a plain Markdown file with an upgrade and
   breaking-changes summary (see [Release Notes Format](#release-notes-format) below),
   then apply with `--notes-file`:

   ```shell
   gh release edit "${NEW_TAG}" --notes-file release-notes.md
   ```

9. **Verify the release published successfully:**

   ```shell
   gh release view "${NEW_TAG}"
   ```

   Confirm `https://pypi.org/project/strif` shows the new version and smoke-test clean
   installation from PyPI:

   ```shell
   uv run --isolated --no-project --with "strif==X.Y.Z" python -c "import strif; print(strif.__version__)"
   ```

## Recovery

- **Build or verification failed (nothing published):** Fix the issue on `master` and cut
  a new commit. Only delete and recreate a tag if it never published to PyPI.
- **PyPI succeeded but GitHub Release failed:** Re-run only the failed `github-release`
  job in GitHub Actions (it reuses the exact uploaded `dist` artifact).
- **Defective artifact already published to PyPI:** Never reuse a version number; yank the
  defective release on PyPI and cut a corrected patch tag (`vX.Y.(Z+1)`).

## Release Notes Format

```markdown
## What's Changed

### Bug Fixes

**Short title of fix**

Description of what was fixed and why it matters.

### New Features

**Short title of feature**

Description of the new capability.

### Breaking Changes

**Short title of breaking change**

Description of what changed and how to migrate.

### Full Changelog

https://github.com/jlevy/strif/compare/vPREVIOUS...vNEW
```

* * *

*This file was built with
[simple-modern-uv](https://github.com/jlevy/simple-modern-uv).*

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
