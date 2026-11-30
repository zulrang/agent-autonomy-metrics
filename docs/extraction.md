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

## T3 Code

Fixtures: `tests/fixtures/t3_code/basic.sql` and `older_migration.sql` (SQL scripts built into SQLite at test time). Goldens: `tests/golden/t3_code/basic.json`, `basic-counts-only.json`, `older-migration.json`. Table names are the `orchestration_v2_projection_*` tables of `statev2.sqlite`; the column and payload shapes come from T3 Code's public source and are not checked against a real database (ADR-0008).

| Evidence | Becomes |
| --- | --- |
| One `threads` row with activity (`updated_at`, or any event) at or after the window start | One Session. The thread ID is its native ID. |
| Provider thread `payload_json.nativeThreadRef` with `driver: claudeAgent` | `provider_ref` = the Claude Code session `nativeId`. Never the `provider_thread_id` column (ADR-0009). Other drivers: no join (unverified). With several Claude provider threads, the active one (`activeProviderThreadId`), else the latest. |
| `lineage.relationshipToParent: fork` | Role `root`, `continues` = the parent thread (ADR-0032). |
| `relationshipToParent: subagent` and `creationSource: provider` | Role `subagent`, parent = the parent thread. |
| A parent thread and an agent start: `creationSource: mcp`, a `delegatedFrom`, or `createdBy: agent` with a `creationSource` present and other than `provider` | Role `delegate`, parent = `lineage.parentThreadId`, else `delegatedFrom.threadId`. This is checked before the plain `subagent` relationship because T3's own `delegate_task` children also carry `subagent`. |
| `relationshipToParent: subagent` with no other evidence | Role `subagent`; with no parent thread, `unknown`. |
| No parent and no relationship | Role `root`. Any other relationship, or a parent with no relationship and no agent start: `unknown`, parent kept. |
| `user_message` turn item (time from its message's `created_at`, else the item's `updated_at`); falls back to `role = user` messages when a database has no such items | Inputs, in time order. The first is the Assignment. |
| Input responder | `scheduledTaskId` → `automated`; else `createdBy` `user` → `human`, `agent` → `orchestrator`, `system` → `automated`; anything else `unknown`. |
| `inputIntent` `steer` or `promoted_queued_to_steer` | A `steer`. |
| Any other later input (`turn_start`, `queued_turn`) | An `answer` if the assistant's last message since the previous input is a plain-text Ask (the classifier), else a `follow_up`. |
| A `user_message` with `idleCompaction`, or `createdBy: agent` with `creationSource: server` | Not an input. T3's own `/compact` housekeeping. The same rule applies when inputs are read from the messages table instead. |
| `compaction` turn item | One more segment (ADR-0023). |
| Last assistant message after the final input, when the classifier says it asks | An unanswered plain-text Ask. Joined to a transcript, the transcript's plain-text asks win. |
| Runtime request `kind: user_input` | A structured Ask at `created_at`, answered at `resolved_at` when `status` is `resolved`, plus an `answer` Intervention. The hash covers `questions` (text and option labels) if the payload has them, else the sorted answer keys (the question IDs). The answer text is never read. |
| Runtime request `kind` `command`, `file-read`, `file-change`, `permission`, `mcp-elicitation`, `dynamic_tool_call` | A permission request, `tool` = the kind. A resolved `decision` of `accept`, `acceptForSession`, `acceptAlways` → approved, `decline` → denied; `cancel`, or any request not resolved → unknown. `auth_refresh` and other kinds are skipped. |
| Responder of a runtime request | `unknown`: the row has no field saying who resolved it. After a join the transcript's `permissionDecision.source` supplies the permission responder. |
| `provider_turns` rows | Turns, `started_at` → `completed_at` (a turn with no start is skipped; no end means a zero-length turn). Tool calls = the turn's `command_execution`, `file_change`, `file_search`, `web_search` and `dynamic_tool` items. |
| `turnTokenUsage` (not `unavailable`) | The turn's input and output tokens, and Session tokens (`cachedInputTokens` → cache read, `cacheCreationTokens` → cache write). `tokenUsage` is a context snapshot, not per-turn usage, and is ignored. |
| Thread `payload.pullRequests[]` (host `github.com`) | PR refs `owner/name#n`. PR URLs in assistant messages are kept too. |
| Thread `payload.branch` | The branch hash. |
| Project `workspace_root`, else thread `payload.worktreePath` | The repository identity, via `cwd` (ADR-0029). T3 stores no git remote. Never written raw. |

Unverified against a real database: that `user_input` request payloads carry `questions`; the `answers` shape; that Codex, Cursor and other drivers' `nativeId` equals their transcript's ID; whether any field says who resolved a request; whether `user_message` items appear for answers to a `user_input` request (assumed not); `run_interrupt_request` items are not read, so T3-side interrupts are not recorded yet.
