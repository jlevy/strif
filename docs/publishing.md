# Publishing Releases

Publish `strif` to [**PyPI**](https://pypi.org/) from GitHub Actions, built on the
[**simple-modern-uv**](https://github.com/jlevy/simple-modern-uv) template.

Thanks to [uv-dynamic-versioning](https://github.com/ninoseki/uv-dynamic-versioning/)
and [`.github/workflows/publish.yml`](../.github/workflows/publish.yml), pushing a
`vX.Y.Z` tag triggers an isolated release build, validates the wheel and sdist,
publishes those exact bytes to PyPI via OIDC Trusted Publishing in a checkout-free job,
and creates the matching GitHub Release.

## First-Time Setup

1. **Get a PyPI account** at [pypi.org](https://pypi.org/) and sign in.

2. **Authorize the repository as a PyPI Trusted Publisher:**

   - Open [PyPI’s publishing settings](https://pypi.org/manage/account/publishing/) and
     register `jlevy/strif` under **Trusted Publisher Management**:
     - PyPI project name: `strif`
     - Owner: `jlevy`
     - Repository: `strif`
     - Workflow name: `publish.yml`
     - Environment name: leave blank until the `pypi` GitHub Environment is configured
       and uncommented in `.github/workflows/publish.yml` (tracked in bead
       `strif-9ldk`).

3. **Create a release** by pushing a `vX.Y.Z` tag (see below).

## Publishing Subsequent Releases

Follow this checklist for each new release.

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
   git diff --exit-code
   ```

   You can also rehearse the exact remote `build-and-verify` job without publishing by
   running `publish.yml` via `workflow_dispatch` on `master`.

4. **Confirm CI is passing on `master`:**

   ```shell
   gh run list --branch master --limit 3
   ```

   The most recent run for the commit you are about to tag must be green (a superseded
   older failure is fine).

5. **Determine the new version number:**

   ```shell
   gh release list --limit 1
   ```

   Use [semantic versioning](https://semver.org/) by default:

   - **Patch** (e.g., `v3.1.0` → `v3.1.1`): bug fixes and minor changes
   - **Minor** (e.g., `v3.1.0` → `v3.2.0`): backward-compatible features
   - **Major** (e.g., `v3.2.0` → `v4.0.0`): breaking changes
   - **Pre-release** (e.g., `v3.2.1rc1`, `v3.2.1a1`, `v3.2.1b1`): use a PEP 440
     pre-release tag (marked as a GitHub pre-release automatically)

   Documented exception: `v3.2.0` remains a minor release despite dropping end-of-life
   Python 3.10 and shipping stricter validation and cache-key bug fixes; see the
   [v3.2.0 release notes](https://github.com/jlevy/strif/releases/tag/v3.2.0). Any
   release with behavioral or breaking changes (including documented exceptions)
   requires curated release notes with an upgrade and breaking-changes summary in step
   8\.

### Create the Release

6. **Tag and push:**

   ```shell
   NEW_TAG="vX.Y.Z"  # Replace with actual version
   git tag "${NEW_TAG}"
   git push origin "${NEW_TAG}"
   ```

   This triggers `.github/workflows/publish.yml` (`cache-mode: none`), which runs three
   isolated jobs:

   - **`build-and-verify`** (`contents: read`): verifies on `v*` tag pushes that the
     tagged commit is an ancestor of `master`, runs locked sync, check-only lint,
     `pytest`, `uv sync --locked --only-group build`,
     `uv build --clear --no-build-isolation --offline --python`, logs
     `sha256sum dist/*`, validates the built artifacts with
     `devtools/verify_package.py`, and uploads `dist/` for 7 days.
   - **`publish-pypi`** (`id-token: write`, checkout-free with `UV_NO_CONFIG=1`):
     downloads the exact artifact by `artifact-id`, verifies the wheel and sdist counts,
     logs `sha256sum dist/*`, and promotes those verified bytes to PyPI via OIDC
     Trusted Publishing.
   - **`github-release`** (`contents: write`, `needs: [build-and-verify, publish-pypi]`):
     downloads the same `artifact-id`, verifies the wheel and sdist counts, and creates
     the GitHub Release attaching the verified wheel and sdist with auto-generated
     release notes.

7. **Watch the workflow:**

   ```shell
   gh run list --workflow=publish.yml --limit 1
   gh run watch
   ```

8. **Curate the release notes:**

   Required whenever a release includes behavioral changes, breaking changes, or upgrade
   notes (including `v3.2.0`); optional only for pure patch releases with no user-facing
   behavioral changes. Author the notes as plain Markdown in a file (see
   [Release Notes Format](#release-notes-format) below), then pass it with
   `--notes-file`. Writing the notes in a file keeps the shell out of the way: release
   notes routinely contain backticks and `$`, which a shell heredoc can evaluate or
   expand.

   ```shell
   gh release edit "${NEW_TAG}" --notes-file release-notes.md
   ```

9. **Verify the published release:**

   ```shell
   gh release view "${NEW_TAG}"
   ```

   Confirm the release appears at <https://pypi.org/project/strif/>. Then smoke-test
   clean installation from PyPI (exempting only the freshly published package so any
   14-day cool-off stays active for transitive resolution):

   ```shell
   uv run --isolated --no-project --exclude-newer-package strif=false --with "strif==X.Y.Z" python -c "import strif; print(strif.__version__)"
   ```

## Recovery

- **Build or verification failed (nothing published):** Fix the issue on `master` and
  cut a new commit. Only delete and recreate a tag if it never published to PyPI.
- **Transient publish or GitHub Release failure:** The `build-and-verify` job retains
  `dist/` for 7 days. Click **Re-run failed jobs** on the failed `Publish to PyPI`
  workflow run to retry `publish-pypi` or `github-release` with the exact validated
  artifacts. Never move a tag after any artifact has become public.
- **Defective artifact already published to PyPI:** PyPI versions are immutable and
  cannot be replaced or reused.
  Yank the defective version in PyPI’s release management UI, note the issue in the
  GitHub Release notes, fix the defect on `master`, and cut a corrected patch tag
  (`vX.Y.(Z+1)`).
- **Compromised workflow or repository credentials:** Revoke the Trusted Publisher in
  [PyPI’s publishing settings](https://pypi.org/manage/account/publishing/), yank any
  affected PyPI versions, and preserve the workflow logs and logged `sha256sum` digests
  to scope which artifacts were affected.
- **Optional PEP 740 attestations:** The workflow publishes with `uv publish` by default
  and logs `sha256sum dist/*` in both `build-and-verify` and `publish-pypi` for
  auditability. To publish PyPI PEP 740 provenance attestations before native
  `uv publish` attestation generation stabilizes, switch the upload step to the reviewed
  `pypa/gh-action-pypi-publish` pin commented inside `publish.yml`.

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

Guidelines:

- Use `## What's Changed` as the top-level heading.
- Group changes under `### Bug Fixes`, `### New Features`, and `### Breaking Changes` as
  appropriate.
- Use `**bold**` for short titles of individual changes, and include technical details
  only when useful to consumers.
- End with the concrete Full Changelog compare link.
  For small releases, a concise bullet list is sufficient.

* * *

*This file was built with
[simple-modern-uv](https://github.com/jlevy/simple-modern-uv).*

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
