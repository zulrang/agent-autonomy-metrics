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

_Accepted, decided by the project owner, 2026-11-29._

The marker is an HTML comment on its own line at the end of the post body:

```
<!-- agent-authored: <agent> -->
```

- **Agent id:** `<agent>` is a short lowercase identifier, such as `claude-code`, `codex`, `hermes` or `cursor`.
- **Placement:** agents add the marker to every PR comment, review, review reply, and PR or issue body they post. The rule lives in the agents' own instructions, outside this repo. This project never writes to GitHub (ADR-0007).
- **Matching:** collectors match the prefix `<!-- agent-authored` anywhere in the body. A match attributes the item as `agent (evidence: marker)`. If an id follows the colon (lowercase letters, digits and hyphens, up to the closing `-->`), it is recorded as the item's agent id. A marker with no id, or a malformed id, is still marker evidence, with the agent id left unknown.
- **Absence proves nothing.** A post without the marker is not assumed to be human. It falls back to the transcript match, and if that fails, to `human (inferred)` under the upper-bound rule above.
