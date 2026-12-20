---
type: is
id: is-01ma9sd0c1999qvexgmxnz901m
title: "metaproc PR #138 G1: failed scalar release adopted by the next launch cannot be retried by concurrent launches"
kind: bug
status: closed
priority: 2
version: 2
labels: []
dependencies: []
parent_id: is-01ma9qsqg3ft9m8q79gd2vjfs8
created_at: 2026-12-20T13:14:04.033Z
updated_at: 2026-12-20T13:58:50.241Z
closed_at: 2026-12-20T13:58:50.241Z
close_reason: "Fixed on metaproc #138 (2b29914b): scalar gates share one pending-release set per namespace; disposition https://github.com/jlevy/metaproc/pull/138#issuecomment-7887962855"
resolution: null
duplicate_of: null
---
Low, regression from f82952b3. src/metaproc/runpool/scalar_admission.py:79-85,131-138,153-172. Review G: https://github.com/jlevy/metaproc/pull/138#pullrequestreview-6430232758
