---
type: is
id: is-01ma7n9pw8pmbpn6mx9xkykqyv
title: "metaproc: audit runpool/host_admission.py for strif#17 Review F, G and round-7 fixes it has not received"
kind: task
status: open
priority: 2
version: 1
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:52.840Z
updated_at: 2026-12-19T17:23:52.840Z
---
src/metaproc/runpool/host_admission.py (2,054 lines at 42b507d) stays in metaproc after the strif swap. It carries its own copy of the staged-rename, guard and tombstone protocol for `slot-<id>/lease.json`, and #138 synced it with strif#17 only through Review E.

Confirmed instance: lost-rename recovery at src/metaproc/runpool/host_admission.py:1796-1809 calls `_inspect_slot_dir(slot_dir)` without `raise_on_error` and accepts a token match alone. strif@43fa7b4 src/strif/mkdir_lock.py:2006-2021 calls `_inspect_lock_path(path, raise_on_error=True)` and also requires the `(dev, ino)` of the staged directory, so a transient ESTALE or EIO during the check cannot orphan a lock that did commit (strif commit 0259d86).

Audit strif commits 3ea0a31 (Review F), 0259d86 and 43fa7b4 (G1-G4), plus the round-7 fixes (Reviews H, I, J, strif bead strif-z9h9), for equivalents in host_admission.py and src/metaproc/io/_lock_fs.py. Backport what applies, each with a failing test first.
