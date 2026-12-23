# Development

## Setting Up uv

This project is set up to use [uv](https://docs.astral.sh/uv/) to manage Python and
dependencies. First, be sure you
[have uv installed](https://docs.astral.sh/uv/getting-started/installation/).

[Fork the project][project-fork] (having your own fork will make it easier to
contribute) and
[clone it](https://docs.github.com/en/repositories/creating-and-managing-repositories/cloning-a-repository).

[project-fork]: https://github.com/jlevy/strif/fork

## Basic Developer Workflows

The `Makefile` simply offers shortcuts to `uv` commands for developer convenience.
(For clarity, GitHub Actions don’t use the Makefile and just call `uv` directly.)

```shell
# Select only the checked-in uv settings so ambient user configuration cannot alter
# dependency resolution or make uv.lock nonportable. The Makefile does this itself.
export UV_CONFIG_FILE="$PWD/uv.toml"

# First, install all dependencies and set up your virtual environment.
# This runs `uv sync --all-extras --all-groups` to install runtime, development,
# optional, and locked build dependencies.
make install

# Locked install matching CI: fails if uv.lock is stale and never rewrites uv.lock.
make install-locked

# Run uv sync, lint, and test:
make

# Build the wheel and source distribution against the locked uv.lock:
make build

# Linting (auto-fixes formatting and lint issues):
make lint

# Linting in check-only mode, matching CI (does not modify files or uv.lock):
make lint-check

# Run tests against the locked uv.lock:
make test

# Full verify-only handoff gate, matching CI (uv lock --check, lint-check, and test):
make check

# Delete all the build artifacts:
make clean

# Upgrade dependencies to compatible versions:
make upgrade

# To run tests by hand:
uv run pytest   # all tests
uv run pytest -s tests/test_files.py  # one test file, showing output

# Build and verify packaged wheel and sdist against the locked uv.lock in an isolated clean environment:
make verify-package

# Dependency management directly with uv:
# Add a new dependency:
uv add package_name
# Add a development dependency:
uv add --dev package_name
# Update to latest compatible versions (including dependencies on git repos):
uv sync --upgrade
# Update a specific package:
uv lock --upgrade-package package_name

# Run a shell within the Python environment:
uv venv
source .venv/bin/activate
```

See [uv docs](https://docs.astral.sh/uv/) for details.

## IDE Setup

If you use VSCode or a fork like Cursor or Windsurf, you can install the following
extensions:

- [Python](https://marketplace.visualstudio.com/items?itemName=ms-python.python)

- [Based Pyright](https://marketplace.visualstudio.com/items?itemName=detachhead.basedpyright)
  for type checking. Note that this extension works with non-Microsoft VSCode forks like
  Cursor.

## Supply Chain Hardening

Dependencies are an attack surface.
Before adding or upgrading any dependency, follow
[**supply-chain-hardening**](https://github.com/jlevy/supply-chain-hardening), a concise
cross-ecosystem guide on installing dependencies safely.
Its key defaults:

- **Cool-off period:** As a balanced default, do not install or upgrade to a release
  less than 14 days old unless a reviewed exception applies; the delay targets the
  window when newly compromised or broken releases are most likely to be detected and
  yanked, though age alone is not proof that a package is safe.
  uv supports a relative
  [dependency cooldown](https://docs.astral.sh/uv/concepts/resolution/#dependency-cooldowns)
  such as `"14 days"`. This project records `exclude-newer` in `uv.toml` as the single
  source of truth; the Makefile, CI, and examples select `uv.toml` explicitly (and the
  Makefile unexports any ambient `UV_EXCLUDE_NEWER`) so user- or system-level
  [uv configuration](https://docs.astral.sh/uv/configuration/files/) cannot leak into
  the committed lockfile or break `--locked` targets.
  Because uv records the cooldown span in `uv.lock`, do not override `UV_EXCLUDE_NEWER`
  in the shell for a one-off `make upgrade`—doing so produces a lockfile that `--locked`
  checks and CI reject.
  To change the window (for example, to `"30 days"`), edit `exclude-newer` in `uv.toml`
  in a reviewed commit and re-lock.
  For an approved fresh-release exception on a single package, keep the global gate
  intact with a package-scoped `exclude-newer-package` entry in `uv.toml`: use a
  timestamped cutoff (`package-name = "YYYY-MM-DDTHH:MM:SSZ"`) for a third-party release
  such as a CVE fix and remove it once the release clears the normal window, or
  `package-name = false` only for a standing first-party exemption.
  Then run `UV_CONFIG_FILE="$PWD/uv.toml" uv lock --upgrade-package package-name` and
  commit `uv.toml` and `uv.lock` together so `--locked` CI reproduces the exact
  resolution.

- **Vet before adding:** Confirm the package is needed, verify its canonical repository
  and spelling (typosquats are common), inspect release notes and lockfile diffs, and
  prefer small, well-tested first-party code over an unnecessary dependency (without
  reimplementing cryptography or security-sensitive parsers).

- **Pin, lock, and audit:** Commit your `uv.lock`, pin GitHub Actions to full commit
  SHAs, and run a vulnerability audit
  (`uv audit --locked --config-file uv.toml --preview-features audit-command` or
  `pip-audit`) after dependency changes.
  Advisory audits catch known vulnerabilities but are not malware scanners.

## Testing on Network Filesystems

See [network-fs-qa.md](network-fs-qa.md) for testing `mkdir_lock` on NFS, SMB, and other
network filesystems.

## Publishing Releases

See [publishing.md](publishing.md) for instructions on publishing to PyPI.

## Documentation

- [uv docs](https://docs.astral.sh/uv/)

- [basedpyright docs](https://docs.basedpyright.com/latest/)

* * *

*This file was built with
[simple-modern-uv](https://github.com/jlevy/simple-modern-uv).*

<!-- This document follows common-doc-guidelines.md.
See github.com/jlevy/practical-prose and review guidelines before editing.
-->
