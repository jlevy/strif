# Makefile for easy development workflows.
# See docs/development.md for docs.
# Note GitHub Actions call uv directly, not this Makefile.

.DEFAULT_GOAL := default

# Use only the checked-in uv.toml (which sets required-version and exclude-newer).
# Otherwise uv merges user- and system-level settings into uv.lock, which can make
# it fail on another machine.
UV_CONFIG_FILE := $(CURDIR)/uv.toml
export UV_CONFIG_FILE

# Keep uv.toml as the single source of truth for exclude-newer so an ambient
# UV_EXCLUDE_NEWER never makes uv.lock appear stale under --locked targets.
unexport UV_EXCLUDE_NEWER

.PHONY: default install install-locked lint lint-check test check upgrade build verify-package clean

default: install lint test

install:
	uv sync --all-extras --all-groups

# Locked sync for verification and build targets; fails instead of rewriting uv.lock.
install-locked:
	uv sync --locked --all-extras --all-groups

lint:
	uv run python devtools/lint.py

# Check-only lint, matching CI (does not modify files or uv.lock).
lint-check:
	uv run --locked python devtools/lint.py --check

test:
	uv run --locked pytest

# Verify-only handoff gate, matching CI (does not modify files or uv.lock).
check:
	uv lock --check
	uv run --locked python devtools/lint.py --check
	uv run --locked pytest

upgrade:
	uv sync --upgrade --all-extras --all-groups

# install-locked verifies uv.lock; --no-sync reuses that synced interpreter for the build.
build: install-locked
	py="$$(uv run --no-sync python -c 'import sys; sys.stdout.write(sys.executable)')" && \
		uv build --clear --no-build-isolation --offline --python "$$py"
	rm -f dist/.gitignore

verify-package: build
	uv run --locked python devtools/verify_package.py --dist-dir dist

clean:
	-rm -rf dist/
	-rm -rf *.egg-info/
	-rm -rf .pytest_cache/
	-rm -rf .ruff_cache/
	-rm -rf .mypy_cache/
	-rm -rf .venv/
	-find . -type d -name "__pycache__" -exec rm -rf {} +
