---
status: accepted
---
# PRs link to Session trees through an evidence chain, centrally

A PR is linked to a Session tree by the first rule that matches, in this order:

1. The full PR URL appears in a transcript (`/pull/<n>` not followed by another digit).
2. The PR's head branch equals a session's `gitBranch`, a T3 thread's branch, or a job gateway branch.
3. The PR's head SHA matches.

Each link records the rule that produced it (its **link method**). PRs with no match are kept unlinked, not dropped.

Linking runs where every host's data meets: on the central host, or on an isolated host for its own data only. A PR is often opened on a different host from the one that did the work, so linking on each host separately would miss matches.
