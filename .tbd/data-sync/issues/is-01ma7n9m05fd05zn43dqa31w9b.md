---
type: is
id: is-01ma7n9m05fd05zn43dqa31w9b
title: "metaproc Stack #139: get a verification review of the unreviewed commits before merge (#138 tail +5,548/-669, #137 head b32aae00)"
kind: task
status: in_progress
priority: 1
version: 2
labels: []
dependencies: []
parent_id: is-01ma7khpac69b9eewd6he1rek7
created_at: 2026-12-19T17:23:49.893Z
updated_at: 2026-12-19T19:15:08.172Z
---
Target: jlevy/metaproc Stack #139 (#137 head b32aae00, #138 head 42b507d8). State verified 2026-12-19 via `gh api`; both PRs open, mergeable_state clean, 4/4 check-runs green (ubuntu only).

Gap: no review covers either current head.
- #138: reviews A and B were submitted at c4f82be0 with dispositions at c4dbd05. Commits 1127a31, bfd0517 and 42b507d (backports of strif#17 review rounds) came later: +5,548/-669 in 7 files, 72% of the PR's additions.
  - +2,990 of that is src/metaproc/io/mkdir_lock.py and tests/test_mkdir_lock.py, which the strif swap deletes.
  - +2,558 stays in metaproc: src/metaproc/runpool/host_admission.py (+1,325/-225), tests/test_runpool_host_admission.py (+939/-27), src/metaproc/io/_lock_fs.py (+190/-74), src/metaproc/io/process_liveness.py (+6/-8), tests/test_process_liveness.py (+98).
- #137: reviews A and B at 702673de, review C at 7892f352 (neither SHA is in the branch any more). Head commit b32aae00 follows the review C dispositions (head 8339344).
- All five reviews are state COMMENTED with "Request changes" verdicts; there is no approval and no verification pass at either head.

Recommended: one verification review scoped to #137's b32aae00 and to the surviving files of #138's tail, not a re-review of mkdir_lock.py. metaproc's policy grants are unanswered (`tbd policy show`: github-editing not-granted, github-merge confirm-every), so any push, comment or merge there needs the user's consent.
