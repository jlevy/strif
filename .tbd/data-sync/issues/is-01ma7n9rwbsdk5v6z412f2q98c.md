---
type: is
id: is-01ma7n9rwbsdk5v6z412f2q98c
title: "strif PR #17: decide before v4.0.0 whether strif.mkdir_lock should resolve to the function or the submodule (__init__.py:11 shadows it)"
kind: task
status: open
priority: 1
version: 1
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:54.891Z
updated_at: 2026-12-19T17:23:54.891Z
---
Target: jlevy/strif PR #17, before v4.0.0 is tagged (release bead strif-2ydv). Line references are at 43fa7b4.

src/strif/__init__.py:11 imports the function `mkdir_lock` into the package namespace. That replaces the package attribute for the submodule of the same name.

Measured against strif@43fa7b4 on Python 3.14:
- `import strif.mkdir_lock as m` binds the function; `m.acquire_mkdir_lock` raises `AttributeError: 'function' object has no attribute 'acquire_mkdir_lock'`.
- pytest `monkeypatch.setattr("strif.mkdir_lock.DEFAULT_LOCK_TIMEOUT_S", ...)` fails: "'function' object at strif.mkdir_lock has no attribute ...".
- These work: `from strif.mkdir_lock import X`, `sys.modules["strif.mkdir_lock"]`, `importlib.import_module("strif.mkdir_lock")`, `unittest.mock.patch("strif.mkdir_lock.X")`.
- strif's own tests work around it: tests/test_mkdir_lock.py:42 uses `importlib.import_module`.

metaproc's shim will import from this path, and changing it after 4.0.0 is a breaking change. Options:
1. Keep it, and document the supported import forms in README.md and docs/mkdir-lock-reference.md.
2. Rename the module so the function and the module no longer collide.

This is a decision for the strif owner; it is not a metaproc blocker (the prototype shim uses `from strif.mkdir_lock import ...`).
