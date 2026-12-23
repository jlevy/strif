---
type: is
id: is-01maj68tfy3yyxq7dw778qrpnh
title: Fold Astral uv file-locking experience and primary-source citations into docs/mkdir-lock-reference.md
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
created_at: 2026-12-23T19:32:53.866Z
updated_at: 2026-12-23T19:42:44.484Z
started_at: 2026-12-23T19:33:04.010Z
closed_at: 2026-12-23T19:42:44.484Z
close_reason: "Landed in c990ddd on PR #24 (13/13 CI checks green including live NFS/SMB loopback, 452 passed locally, Metabrowser guided review ready): added astral-sh/uv primary-source evidence and citations, pre-freeze mkdir_lock/v1.0 cross-language/Rust-interop spec tightenings, Rust syscall appendix, strict RFC 8259 JSON parse_constant check, u64 start_ticks bound, and LF-only Linux fdinfo/mountinfo splitting."
resolution: null
duplicate_of: null
---
Integrate primary-source findings from astral-sh/uv (088beee1, v0.14.0) into Part 1 and Primary-Source References of docs/mkdir-lock-reference.md: lock-free content-addressed cache + atomic publish architecture, macOS ExFAT RENAME_EXCL->ENOTSUP (#16859), NFS client-vs-server flock/fcntl asymmetry (#18073), NFSv4 O_RDONLY EBADF (#18061), permanent .lock retention (#8032), Lustre ENOSYS (#13626) / ossfs EOPNOTSUPP (#13302), NFS .nfs* silly-rename failures (#12036), and async blocking-pool exhaustion (#22348).
