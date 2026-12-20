---
type: is
id: is-01ma9sdfw20a78tstwy171hbya
title: "metaproc PR #141 C2: invalid STRIF_LOCK_INSTANCE_ID crashes read-only commands (status, pulse, pool host-slots)"
kind: bug
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma9qsqg3ft9m8q79gd2vjfs8
created_at: 2026-12-20T13:14:19.906Z
updated_at: 2026-12-20T13:58:52.079Z
closed_at: 2026-12-20T13:58:52.079Z
close_reason: "Fixed on metaproc #141 (f65c7f14, 61f71654, 982df946; head 982df946); disposition https://github.com/jlevy/metaproc/pull/141#issuecomment-7887993441"
resolution: null
duplicate_of: null
---
Low. io/process_liveness.py:883,310-320; engine/run_status.py:533; commands/pulse.py:132; runpool/host_admission.py:1584; metabrowser_plugin/sidekick.py:432. Review C: https://github.com/jlevy/metaproc/pull/141#pullrequestreview-6430232949
