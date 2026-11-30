---
status: accepted
---
# PR comment attribution is evidence-based, with human as an upper bound

Agents post PR comments and reviews through `gh` with the owner's token, so the author login cannot tell a human from an agent. Each comment and each APPROVED review is attributed as either:

- `agent (evidence: <type>)`: a collected transcript in the window contains the posting call (`gh pr comment`, `gh api` and similar), or contains the comment URL or ID that the call returned.
- `human (inferred)`: no such evidence was found.

Missing transcripts can only push agent comments into `human (inferred)`. The human share is therefore reported as an upper bound, alongside a **coverage** figure: the share of the window's expected hosts and sources that were actually collected.

Cursor Bugbot findings are identified by their markers (`BUGBOT_REVIEW`, `BUGBOT_BUG_ID`), not by login, because the same app also authors PRs.

## Agent marker convention

_Accepted, decided by Roger, 2026-11-29._

The marker is exactly:

```
<!-- agent-authored -->
```

- **Placement:** an agent puts the marker on its own line at the end of the body of every PR comment, review and review reply it posts, and of every PR or issue body it writes. The rule lives in the agents' own instructions, outside this repo. This project never writes to GitHub (ADR-0007).
- **Matching:** the collector matches the exact string anywhere in the body. Matching is case-sensitive, with no pattern and no whitespace variants.
- **Evidence:** a match attributes the item as `agent (evidence: marker)`.
- **Absence proves nothing.** Agents may forget the marker. A comment without it falls back to transcript cross-reference, and if that finds nothing, to `human (inferred)`. The human share stays an upper bound.
- **No back-dating:** comments from before the convention started stay `human (inferred)` unless a transcript cross-reference proves otherwise.
