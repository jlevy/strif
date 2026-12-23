---
type: is
id: is-01maagpzcmz4nrdx84rhb7t8g1
title: "Stabilize and simplify strif.mkdir_lock before v4.0.0 / mkdir_lock/v1.0 freeze (stacked PR on #17)"
kind: epic
status: in_progress
priority: 1
version: 26
delegate: antigravity-72e84a5c@192.168.2.128
labels: []
dependencies:
  - type: blocks
    target: is-01m9y0k6q9aw1fnjs177msgyan
child_order_hints:
  - is-01maagpzsfjs1e2xknwt8vecnk
  - is-01maagq05c7vwdbdnbgjb5ysez
  - is-01maagq0g41pppnatgh6me9zd9
  - is-01maagq0tyagepcfh2fx53m2aa
  - is-01maagq15hw1mqtemb1br9qsd2
  - is-01maagq1gmkhbdgababgd8bhe2
  - is-01maaknsfh98y48hsrybwm53hg
  - is-01maaknt07w4ng9crpzera3maz
  - is-01mac4z3m0dmf1ymxwf7zt9axv
  - is-01maf2ztjmjs3kjag42p2gjhff
  - is-01maf7776snt9n76fx7d4gazvv
  - is-01maf777kgxmmmyhn975cfyvcy
  - is-01maf777z8pcwxyj0vs4kzmfdc
  - is-01maf778b0y4vg1sjgsym0f37q
  - is-01mah31q99n8hdh7cmf4xkryxy
  - is-01mah31qm4eh5bxkpjjvzdz38j
  - is-01mah31qyj3t3qfzh22xnzg3wm
  - is-01mah31r8j58qn14v0h5gf0e7v
  - is-01mah31rjt6abf2wdqt2df5p3m
  - is-01mah31rxrrdyd6463vqtxp5bf
  - is-01maj68tfy3yyxq7dw778qrpnh
  - is-01maj68v2wwhk23qdpjnq1nt30
hold: null
hold_until: null
created_at: 2026-12-20T20:01:27.954Z
updated_at: 2026-12-23T19:32:54.490Z
started_at: 2026-12-20T20:02:09.016Z
---
Unified pre-freeze stabilization, token-named owner-file protocol (owner-<token>.json + retire-<attempt_id>.json), and Audit A + Astra Review P (P1-P9) fixes on top of jlevy/strif#17 (feat/file-locking @ 1e8555e3). Delivered as a formal 3-layer GitHub Stack so the author and Astra can review cleanly before squash-merging and cutting v4.0.0 (strif-2ydv): Layer 1 feat/file-locking (#17 @ 1e8555e3) -> Layer 2 docs/mkdir-lock-v1-spec (4044321, first-principles design & normative mkdir_lock/v1.0 spec) -> Layer 3 refactor/mkdir-lock-v1-impl (unified implementation, regression suite, README). Related: strif-u6p5, strif-zbpl.
