---
type: is
id: is-01makvhr5dca5s69cd8qap2w8r
title: "acquire_mkdir_lock: an interrupt on its last line loses the handle and leaves the lock held"
kind: bug
status: open
priority: 3
version: 1
labels: []
dependencies: []
parent_id: is-01mah5wpx0qjm0wwdhhr7n5f06
created_at: 2026-12-24T11:04:00.941Z
updated_at: 2026-12-24T11:04:00.941Z
---
Found by injection in two reviews; not new in PR 24. If a KeyboardInterrupt arrives on the finally: line of acquire_mkdir_lock() after a successful commit, the caller gets no handle and the lock stays held until the process exits. Very small window. Decide: release in that window, or document it.
