# Event-extraction rules

How each source's fields become Sessions, interaction events, responders and turns. `docs/deferred.md` left these rules to be settled next to each source's first synthetic fixtures. Each section names the fixture and golden file that pin it. When a rule changes, its fixture and golden change in the same commit.

Rules shared by every source:

- A field that is missing or holds a value not listed here maps to `unknown` (ADR-0010).
- Text is never written. An Ask stores the keyed hash and length of its normalized text (ADR-0012). A structured Ask hashes its question together with its option labels (ADR-0025).
- A **turn** runs from the input that starts it to the agent's last line before the next input. A Stop that waits on a human, such as a structured Ask, ends the turn, and the answer starts a new one. Idle waits therefore never count as active agent time (ADR-0024).
- A plain-text Ask is the agent's last message before a Stop, when the plain-text ask classifier (`agent_autonomy_metrics/classify.py`, version 1) labels it an ask. Its labeled synthetic set is `tests/fixtures/classifier/plain_text_ask_v1.jsonl`.
- The input after a plain-text or structured Ask is an `answer`. Any other input after a Stop is a `follow_up`.
- PR URLs (`github.com/<owner>/<name>/pull/<n>`, with `n` a positive number not followed by another digit) seen anywhere are kept as `owner/name#n` for linking (ADR-0016).
- A shell call that posts to GitHub (`gh pr comment`, `gh pr review`, `gh issue comment`, or `gh api` against comments, reviews, replies or GraphQL) is kept as a GitHub post, with its target PR when the command names one and the comment or review IDs its output printed (ADR-0015).
- Hex strings of 7 to 40 characters printed by a `git` command are kept as commit SHAs for head-SHA linking.

## Claude Code

Fixture: `tests/fixtures/claude_code/basic/`. Golden: `tests/golden/claude_code/basic.json`.

| Evidence | Becomes |
| --- | --- |
| One `.jsonl` file | One Session. `sessionId` is its native ID. |
| A file whose first line has `isSidechain: true` (usually `<session>/subagents/agent-<id>.jsonl`) | A Session with role `subagent`, native ID `<sessionId>/<agentId>`, and parent `sessionId`. Its Assignment comes from the `orchestrator` unless a field says otherwise. |
| Lines whose `isSidechain` differs from the file's first line | Skipped. They belong to the subagent. |
| `isMeta: true`, `isCompactSummary: true` | Not inputs. Skipped. |
| `type: system`, `subtype: compact_boundary` | A new segment of the same Session (ADR-0023). |
| First prompt line | The Assignment. |
| Later prompt line while a tool call is still waiting for its result | A `steer`. It does not end the turn. A call is no longer waiting once an interrupt or a new assistant message without a tool call follows it, because then no result will come. |
| Later prompt line otherwise | An `answer` or a `follow_up` (see above). |
| Prompt text starting `[Request interrupted by user` | An `interrupt`. The responder is `human` in the CLI and `unknown` under T3. |
| Prompt responder | From `origin.kind` (`human`, `peer` → `orchestrator`, `task-notification` → `automated`), else `turnOrigin` (`human`, `peer` → `orchestrator`, `scheduled` and `task_notification` → `automated`), else `promptSource` (`typed` and `suggestion_accepted` → `human`, `system` → `automated`). `sdk` and anything else is `unknown`. |
| `AskUserQuestion` tool call | A structured Ask. Its tool result is the answer, `human` in the CLI and `unknown` under T3. An ask still waiting when the transcript ends is kept, unanswered. |
| `permissionDecision` on a tool result line | A permission request: `decision` `allow` → approved, `deny` → denied. `source` `config` → `automated`, `user_*` → `human`. The decision time is unknown, because the result line is written when the tool finishes, not when the decision was made. |
| `toolUseResult.toolDenialKind` with no `permissionDecision` | A denied permission request, `human` when the kind names the user. |
| `message.usage` | Tokens, counted once per `message.id` because streamed parts repeat it. |
| `costUSD` | Summed into the Session's cost. |
| `isApiErrorMessage: true` | One error. |
| `cwd`, `gitBranch` | Repository identity and branch hash. `HEAD` is not a branch. A field that isn't non-empty text counts as missing, here and for `sessionId` and `agentId`. |
| A Session whose Assignment came from a `peer` | Role `unknown`: the transcript shows another agent started it but doesn't say which Session. |

Under T3 Code (`entrypoint: t3-code`), every prompt is `sdk`, so the transcript's inputs are `unknown`. The T3 Code thread supplies them when the two records join (ADR-0009).
