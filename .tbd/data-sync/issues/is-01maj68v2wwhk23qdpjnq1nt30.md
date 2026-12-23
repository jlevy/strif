---
type: is
id: is-01maj68v2wwhk23qdpjnq1nt30
title: Apply pre-freeze mkdir_lock/v1.0 cross-language / Rust-interop spec clarifications and tiny Python reader tightenings
kind: task
status: closed
priority: 2
version: 3
delegate: antigravity-72e84a5c@spud10.local
labels: []
dependencies: []
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
review: null
created_at: 2026-12-23T19:32:54.490Z
updated_at: 2026-12-23T19:42:44.510Z
started_at: 2026-12-23T19:33:04.409Z
closed_at: 2026-12-23T19:42:44.510Z
close_reason: "Landed in c990ddd on PR #24 (13/13 CI checks green including live NFS/SMB loopback, 452 passed locally, Metabrowser guided review ready): added astral-sh/uv primary-source evidence and citations, pre-freeze mkdir_lock/v1.0 cross-language/Rust-interop spec tightenings, Rust syscall appendix, strict RFC 8259 JSON parse_constant check, u64 start_ticks bound, and LF-only Linux fdinfo/mountinfo splitting."
resolution: null
duplicate_of: null
---
Tighten docs/mkdir-lock-reference.md Part 2 and src/strif/mkdir_locking.py before v4.0.0 freeze with zero wire-format change or complexity: pin Windows owner.host to GetHostNameW/ComputerNameDnsHostname, pin machine_id normalization (macOS non-zero, Linux fallthrough, Windows REG_SZ verbatim case), clarify non-UTF-8/surrogate rejection and NAME_MAX-9 enforcement, remove unreachable Windows Rule 2 GetDriveTypeW bullet, note non-Linux null pidns in Rule 1, enforce strict RFC 8259 JSON (reject NaN/Infinity via parse_constant), bound start_ticks to [0, 2^64-1], and use .split('\n') in Linux fdinfo/mountinfo readers.
