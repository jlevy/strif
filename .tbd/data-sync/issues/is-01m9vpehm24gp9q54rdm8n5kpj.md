---
type: is
id: is-01m9vpehm24gp9q54rdm8n5kpj
title: "PR #18 C7: Clamping hides invalid literal widths"
kind: bug
status: closed
priority: 2
version: 3
delegate: antigravity-7bc8be6f@macbookpro
labels: []
dependencies: []
parent_id: is-01m9vpe6zy8vsf9k2g99bajhfx
hold: null
hold_until: null
review: null
created_at: 2026-12-15T01:53:06.689Z
updated_at: 2026-12-15T02:18:38.008Z
started_at: 2026-12-15T01:53:08.016Z
closed_at: 2026-12-15T02:18:38.008Z
close_reason: "fixed: in `b800fea` / `805a17a`: added `_check_literal_digit_overflow` / `_digit_run_exceeds_maxsize` checking literal widths/precisions against `sys.maxsize` in O(len) before digit clamp"
resolution: null
duplicate_of: null
---
PR #18 C7 (Medium) at src/strif/string_template.py:51
Review: https://github.com/jlevy/strif/pull/18#pullrequestreview-6342916483
Thread: https://github.com/jlevy/strif/pull/18#discussion_r4923056977
