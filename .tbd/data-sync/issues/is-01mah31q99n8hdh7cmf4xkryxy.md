---
type: is
id: is-01mah31q99n8hdh7cmf4xkryxy
title: "Review Q (Layer 2): split Part 2 normative contract vs implementation notes, codify Q1/Q3/Q4/Q5/Q6/Q7/Q11, and refine SQLite-first hot local guidance"
kind: task
status: closed
priority: 1
version: 4
delegate: antigravity-72e84a5c@spud10.local
labels: []
dependencies:
  - type: blocks
    target: is-01mah31qm4eh5bxkpjjvzdz38j
parent_id: is-01maagpzcmz4nrdx84rhb7t8g1
hold: null
hold_until: null
review: null
created_at: 2026-12-23T09:17:21.063Z
updated_at: 2026-12-23T11:24:58.113Z
started_at: 2026-12-23T10:01:22.283Z
closed_at: 2026-12-23T11:24:58.113Z
close_reason: "Delivered on Layer 2 (PR #21 @ b381328, 11/11 CI green, independently approved) and included in standalone PR #24 (0328832)."
resolution: null
duplicate_of: null
---
Layer 2 (docs/mkdir-lock-v1-spec, PR #21): Address Review Q doc/spec findings before v1.0 freeze: (Q9) split Part 2 cleanly into a short normative wire/interoperability contract (zero private Python _names, os./threading/ctypes internals) and non-normative CPython implementation notes; (Q1) Linux create_time-only (start_ticks: null) may confirm running or return unknown, never dead; (Q3) earlier-boot reclaim requires known local-only FS + token timestamp < boot_time - 60s with full rationale explaining cloned-VM baked machine-id hazards on shared mounts; (Q4) fsync=True default with ext4 auto_da_alloc power-cut rationale & ~0.9-2ms cost; (Q5) retiring own owner-<token>.json succeeds despite foreign siblings; (Q6) ENOSPC/EDQUOT/EACCES/EPERM unlink fallback on release; (Q7) remove (dev, ino) release binding; (Q11) make lock_name informational/optional; (Q14) align own-token & timeout wording; prioritize SQLite WAL / transactional DBs over unqualified flock for hot local state while incorporating py-filelock's host-local guidance.
