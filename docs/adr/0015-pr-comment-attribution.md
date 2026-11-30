---
status: accepted
---
# PR comment attribution is evidence-based, with human as an upper bound

Agents post PR comments and reviews through `gh` with the owner's token, so the author login cannot tell a human from an agent. Each comment and each APPROVED review is attributed as either:

- `agent (evidence: <type>)`: a collected transcript in the window contains the posting call (`gh pr comment`, `gh api` and similar), or contains the comment URL or ID that the call returned.
- `human (inferred)`: no such evidence was found.

Missing transcripts can only push agent comments into `human (inferred)`. The human share is therefore reported as an upper bound, alongside a **coverage** figure: the share of the window's expected hosts and sources that were actually collected.

Cursor Bugbot findings are identified by their markers (`BUGBOT_REVIEW`, `BUGBOT_BUG_ID`), not by login, because the same app also authors PRs.

## Recommended convention (not yet adopted)

Agents could add a hidden marker, such as an HTML comment, to everything they post. That would make attribution exact without a cross-host join. Adopting it means changing agent instructions outside this repo, so the decision is pending with the owner. The collector will honor such a marker as evidence if one is present, but nothing in this design depends on it.
