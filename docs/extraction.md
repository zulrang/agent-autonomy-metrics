# Event-extraction rules

How each source's fields become Sessions, interaction events, responders and turns. `docs/deferred.md` left these rules to be settled next to each source's first synthetic fixtures. Each section names the fixture and golden file that pin it. When a rule changes, its fixture and golden change in the same commit.

Rules shared by every source:

- A field that is missing or holds a value not listed here maps to `unknown` (ADR-0010).
- Text is never written. An Ask stores the keyed hash and length of its normalized text (ADR-0012). A structured Ask hashes its question together with its option labels (ADR-0025).
- A **turn** runs from the input that starts it to the agent's last line before the next input. A Stop that waits on a human, such as a structured Ask, ends the turn, and the answer starts a new one. Idle waits therefore never count as active agent time (ADR-0024).
- A turn may carry **waits**: the time it spent waiting on model inference and the time it spent waiting on tools (ADR-0046). `WaitClock` (`agent_autonomy_metrics/sources/common.py`) computes them from the turn's lines, and a source that can't time a turn leaves them empty, never zero. Inference is the time from an input to the model (the turn's start, a tool result, a notification, a steer) to the model's output. Output nobody asked for after a finished reply, such as a scheduled delivery appended to a chat session or a reply to a notification that has not arrived yet, is not inference. A reply that was written as several lines still counts whole. Calls in flight together form one batch, and the span from its first call to its last result is one tool wait, counted once. A batch adds nothing when it included a delegation to another agent (that agent's own Session turns carry the time), a structured ask, or a call a person held open at a permission prompt, and neither does a call that never returned. There is no cap on a gap. Each source's rules are in its section.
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
| `AskUserQuestion` tool call | A structured Ask. Its tool result is the answer. The answer is `human` when the result line's `permissionDecision.source` is a `user_*` value (the same table as permission decisions), under any entrypoint. Without one it is `human` in the CLI and `unknown` under T3. An ask still waiting when the transcript ends is kept, unanswered. |
| `permissionDecision` on a tool result line | A permission request: `decision` `allow` → approved, `deny` → denied. `source` `config` → `automated`; `user_temporary`, `user_permanent`, `user_reject`, `user_abort` → `human`; anything else `unknown`. The decision time is unknown, because the result line is written when the tool finishes, not when the decision was made. |
| `toolDenialKind` with no `permissionDecision` | A denied permission request. Read from the line's top level (there `toolUseResult` is often a plain string), else from `toolUseResult` when that is an object. `permission-rule` → `automated`; `user_reject`, `user_abort` → `human`; `automode-blocked` (auto mode's model classifier) and anything else → `unknown`. |
| `message.usage` | Tokens, counted once per `message.id` because streamed parts repeat it. |
| Turn waits | Model output is any assistant line without a tool call, and it is final when its `message.stop_reason` is `end_turn` (further lines of the same message id still count). An `attachment` line (a background-task notification) that arrives while the agent is idle after a final reply starts the wait for its reply; attachments are otherwise ignored. A steer is an input. `tool_use` is a call, and its `tool_result` is its return. The `Agent` and `Task` tools (a subagent runs in its own Session), `AskUserQuestion`, and a result whose `permissionDecision.source` (or `toolDenialKind`) names a person are excluded from tool time. A new assistant message without a tool call abandons the calls still waiting. Fixture: `tests/test_turn_waits.py`. |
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
| Input responder | `scheduledTaskId` → `automated`; else `createdBy` `user` → `human`, `agent` → `orchestrator`, `system` → `automated`; else `creationSource` `web`, `mobile` → `human`, `mcp`, `provider` → `orchestrator`; anything else `unknown`. The item's fields win over its message's. |
| `inputIntent` `steer` or `promoted_queued_to_steer` | A `steer`. |
| Any other later input (`turn_start`, `queued_turn`) | An `answer` if the assistant's last message since the previous input is a plain-text Ask (the classifier), else a `follow_up`. When a `run_interrupt_request` falls between that message and the input, the run was stopped instead: the Ask stays unanswered and the input is a `follow_up`. |
| A `user_message` with `idleCompaction`, or `createdBy: agent` with `creationSource: server` | Not an input. T3's own `/compact` housekeeping. The same rule applies when inputs are read from the messages table instead. |
| `compaction` turn item | One more segment (ADR-0023). |
| `run_interrupt_request` turn item (time from its payload `createdAt`, else the item's `updated_at`) | An `interrupt`. `message` starting `Stopped by user` → `human`, `Stopped by an agent` → `orchestrator`, anything else `unknown`. Other `run_interrupt_*` items repeat a request and are skipped. After a join these are the Session's interrupts, because T3 Code supplies the inputs. |
| Last assistant message after the final input, when the classifier says it asks | An unanswered plain-text Ask. Joined to a transcript, the transcript's plain-text asks win. |
| Runtime request `kind: user_input` | A structured Ask at `created_at`, answered at `resolved_at` when `status` is `resolved`, plus an `answer` Intervention. The hash covers `questions` (text and option labels) if the payload has them, else the sorted answer keys (the question IDs). When there are no answer keys, or all of them are generic (`q<n>`, `q<n>_other`), the Ask has no hash and length 0 (ADR-0044). The answer text is never read. |
| Runtime request `kind` `command`, `file-read`, `file-change`, `permission`, `mcp-elicitation`, `dynamic_tool_call` | A permission request, `tool` = the kind. A resolved `decision` of `accept`, `acceptForSession`, `acceptAlways` → approved, `decline` → denied; `cancel`, or any request not resolved → unknown. `auth_refresh` and other kinds are skipped. |
| Responder of a runtime request | `unknown`: the row has no field saying who resolved it. After a join the transcript's `permissionDecision.source` supplies the permission responder. |
| `provider_turns` rows | Turns, `started_at` → `completed_at` (a turn with no start is skipped; no end means a zero-length turn). Tool calls = the turn's `command_execution`, `file_change`, `file_search`, `web_search` and `dynamic_tool` items. |
| Turn waits | None for the Session's own turns: `provider_turns` carries only a start and an end. A thread joined to a Claude Code transcript takes the transcript's turns, with their waits (ADR-0009). |
| `turnTokenUsage` (not `unavailable`) | The turn's input and output tokens, and Session tokens (`cachedInputTokens` → cache read, `cacheCreationTokens` → cache write). `tokenUsage` is a context snapshot, not per-turn usage, and is ignored. |
| Thread `payload.pullRequests[]` (host `github.com`) | PR refs `owner/name#n`. PR URLs in assistant messages are kept too. |
| Thread `payload.branch` | The branch hash. |
| Project `workspace_root`, else thread `payload.worktreePath` | The repository identity, via `cwd` (ADR-0029). T3 stores no git remote. Never written raw. |

Unverified against a real database: that `user_input` request payloads carry `questions`; that Codex, Cursor and other drivers' `nativeId` equals their transcript's ID; whether `user_message` items appear for answers to a `user_input` request (assumed not). Checked on a real host: no field says who resolved a runtime request, and `answers` is keyed by question ID, generic (`q1`, `q1_other`) for some drivers.

## Codex

Fixture: `tests/fixtures/codex/basic/sessions/`. Golden: `tests/golden/codex/basic.json`. The format comes from the public Codex source code only. No real rollout was read, and the points marked (unverified) are guesses about older or newer Codex versions. Codex is a one-time historical import (ADR-0014).

Codex persists neither who typed an input nor approval outcomes, so every responder is `unknown` and no permission requests are emitted (`docs/deferred.md`).

| Evidence | Becomes |
| --- | --- |
| One `rollout-*.jsonl` file | One Session. `session_meta.payload.id` is its native ID (the uuid in the file name when absent). |
| `session_meta.payload.git` | `branch`, `repository_url` (repository identity) and, with `cwd`, the repository fallback. |
| `source` `{"subagent": {"thread_spawn": {"parent_thread_id"}}}` | Role `subagent`, parent `parent_thread_id`. Any other subagent kind is a `subagent` only when `payload.parent_thread_id` names a parent, else `unknown`. |
| `source` `cli`, `vscode`, `exec`, `mcp` | Role `root`. A missing, `unknown`, `custom` or `internal` source is `unknown`. |
| `event_msg` `user_message` | An input. The file's inputs come from one view only: `user_message` events; else (paginated history, unverified field names) `item_completed` items of type `UserMessage`; else `response_item` messages with role `user` that are not injected context (a full `<tag>...</tag>` wrapper or `# AGENTS.md ...`). |
| First input | The Assignment. A later input is an `answer` or a `follow_up` (see above). |
| `turn_aborted` with reason `interrupted` | An `interrupt`. It is a Stop, so the agent message before it may be a plain-text ask. Other reasons only end the turn. |
| Last agent message before `turn_complete`, an interrupt or the next input | The plain-text Ask, if the classifier says so. `turn_complete.last_agent_message` wins over earlier messages. A tool call after a message discards it. |
| `turn_started` and `turn_complete` / `turn_aborted` (`task_started` and `task_complete` in older versions, unverified) | A turn, from epoch-second `started_at` and `completed_at`. Without any marker, a turn runs from an input to the last line before the next input. |
| `response_item` `function_call`, `custom_tool_call`, `local_shell_call` | A tool call in the open turn. |
| Turn waits | Model output is an assistant message (`response_item` or `agent_message`) or a `reasoning` item. A call is a `function_call`, `custom_tool_call` or `local_shell_call`, returned by the output with its `call_id`. `spawn_agent`, `send_input`, `wait_agent`, `wait`, `close_agent`, `resume_agent` and `request_user_input` are excluded. An aborted turn abandons the calls still waiting. Codex gets no end-of-reply rule: a turn's end already closes the clock, and a Codex turn has no session-long delivery path. Codex persists no approval outcomes, so a command held at an approval prompt counts as tool time (unverified: the names of the agent tools). Fixture: `tests/test_turn_waits.py`. |
| Shell command and its `function_call_output` / `custom_tool_call_output` | GitHub posts and commit SHAs, as for Claude Code. The command is `arguments.command` (or `cmd`) or `action.command`; a `bash -lc <script>` list is the script. Output wrapped as `{"output": ...}` (older versions, unverified) is unwrapped. |
| Last `token_count` `info.total_token_usage` | Tokens. `input` is `input_tokens` minus `cached_input_tokens`, because Codex counts cached input inside input. `cache_read` is `cached_input_tokens`, `cache_write` is `cache_write_input_tokens`. |
| `compacted` line, `context_compacted` event, `compaction` response item | A new segment. One compaction usually leaves all of them, so the count is the largest of the three, not their sum. |
| PR URLs anywhere in a line | `pr_refs`. |

Not read: `turn_context` (approval policy and reviewer are configuration, not outcomes), `token_usage_record`, `inter_agent_communication`, compressed rollouts, and the `<uuid>_<rollout_id>` copies left by `thread/revert` while the original file exists, because they repeat its native ID. A revert copy whose original is gone is read. Cost and errors are not recorded, so `cost_usd` is empty and `errors` is 0.

## Cursor

Fixture: `tests/fixtures/cursor_agent/basic/projects/`, Golden: `tests/golden/cursor_agent/basic.json`. The fixture is an ASSUMED format, built from public forum samples and not verified against real data (`tests/fixtures/cursor_agent/README.md`). The reader is deliberately minimal (ADR-0009: every role is `unknown`; every responder is `unknown`).

| Evidence | Becomes |
| --- | --- |
| One `agent-transcripts/**/<id>.jsonl` file | One Session. The file stem (the conversation id) is its native ID. |
| A file under `<conversation>/subagents/` | Its own Session, native ID `<conversation>/<id>`, parent the conversation. Its role stays `unknown`. |
| Lines with `role` `user` or `assistant` | Read. Other rows (such as the old `turn_ended` row) are skipped. |
| `<timestamp>...</timestamp>` in user text | The time of that input, parsed with English month and AM/PM names whatever the process locale is, and read as UTC because it carries no zone (so it can be hours off). Inputs without a tag take the latest time seen before them, else the session start. |
| Session start and end | Start is the earliest tag, else the file mtime. End is the latest of the mtime and the tags. |
| First user message | The Assignment. A later one is an `answer` when the last assistant text before it is a plain-text ask, else a `follow_up`. |
| `tool_use` blocks | Tool calls. Each input starts one turn of zero length (nothing inside a turn is timestamped), so `active_seconds` is 0 and only the tool-call count is meaningful. |
| Turn waits | None: a turn has no timestamps inside it, so its waits are empty. |
| PR URLs in any block | `pr_refs`. |

No tokens, cost, branch, repository, GitHub posts or commit SHAs: the transcripts hold none of them (tool results are not recorded).

## GitHub

Fixtures: `tests/fixtures/github/` (`search.json`, `prs.json`, synthetic GraphQL responses). Golden: `tests/golden/github/basic.json`.

The reader runs only `gh api graphql` read queries (ADR-0007) and produces PR records; linking and attribution happen in the merge (ADR-0015, ADR-0016). Response shapes follow the public GraphQL schema; no real response has been checked (unverified).

| Evidence | Becomes |
| --- | --- |
| Config `owners` entry `owner` / `owner/repo` | Search qualifier `user:owner` / `repo:owner/repo`. A result outside the allowlist is dropped (ADR-0031). |
| Per entry: an `updated:>=<since>` search (`YYYY-MM-DDTHH:MM:SS+00:00`, GitHub's documented syntax, rounded down to the second), plus an `is:open` search | The PRs to read: those updated in the window and every open PR (ADR-0021). Paginated 100 at a time. GitHub search returns at most 1,000 results per query; a search that matched more is noted in the log. |
| The PRs found, 20 per aliased query | One PR record each. Nested lists are read 100 at a time; items past 100 in one list are not read, and a note goes to stderr (unverified against real PRs). |
| `state` OPEN / MERGED / CLOSED | `open` / `merged` / `closed`, with `createdAt`, `closedAt`, `mergedAt`. |
| `headRefName`, `headRefOid` | Branch hash, and the lowercase head SHA. |
| Issue comment | A comment of kind `issue_comment`. ID is `databaseId` (matches `#issuecomment-<id>`). A comment is identified by its kind and ID together, because each kind numbers its IDs separately. |
| Review-thread comment | `review_comment` (`#discussion_r<id>`). A `PENDING` one belongs to an unsubmitted draft review and is skipped, both as a comment and as a "Fixed in" reply. |
| Review that is APPROVED or has a non-empty body | `review` with its state (`#pullrequestreview-<id>`), timed at `submittedAt` (when it was posted), else `createdAt`. Other empty reviews, and `PENDING` drafts, are skipped. |
| Author `__typename` Bot | `author_is_bot`. Logins and bodies are never kept. |
| Body has `<!-- BUGBOT_REVIEW -->` or `<!-- BUGBOT_BUG_ID:` | `is_bugbot`, whoever the author is. |
| Body has the prefix `<!-- agent-authored` | Agent marker. The id is the text after the colon if it is lowercase letters, digits and hyphens, else none (ADR-0015). |
| Thread comment with `<!-- BUGBOT_BUG_ID: <id> -->` | A finding. Severity from `**Low/Medium/High Severity**`, else `unknown`. A bug ID reported in several threads is one finding: first reported at the earliest time, with the furthest outcome (fixed, then dismissed, then open). |
| A later reply in that thread starting "Fixed in `<sha>`" | The finding is `fixed`, at the reply's time. |
| No such reply, thread resolved | `dismissed`. |
| No such reply, thread unresolved | `open`. |
| `gh` missing, non-zero exit, or GraphQL errors | The source fails for the run and the batch records the error type. |

## Hermes Agent

Fixtures: `tests/fixtures/hermes/default.sql` (profile `default`, every case below), `work.sql` (profile `work`: the same tables with reversed column order and extra unused columns, to pin selection by column name) and `legacy.sql` (an older schema without `rewind_count`, `message_uid`, `created_source`, `git_repo_root`). Each script builds a throwaway SQLite database at test time. Goldens: `tests/golden/hermes/default.json`, `default-counts-only.json`, `work.json`, `work-as-default.json`, `legacy.json`. The config entry's `label` is the profile and becomes `source_label`. The goldens are read with `orchestrator_prefixes: ["ORCH-TEST:"]`.

Window: a Session is kept when its `started_at`, its `ended_at` or any of its message timestamps (epoch seconds, normalized to UTC) is at or after the run's start. A folded chain (below) counts as one Session.

| Evidence | Becomes |
| --- | --- |
| One `sessions` row | One Session. `id` is its native ID. A row with no messages is still a Session, and its `end_reason` is kept; the report treats its tree as empty (`docs/metrics.md`). |
| `parent_session_id` set and `source = 'subagent'` | Role `delegate`, parent = the parent's ID in the same profile (ADR-0023). Its Assignment is `orchestrator`. |
| `parent_session_id` set, not `subagent`, sharing a cli/tui/desktop/acp or chat-platform value (in `created_source` or `source`) with the parent | Role `root` with `continues` pointing at the parent (ADR-0032). |
| `parent_session_id` set, anything else | Role `unknown`, parent kept. |
| Parent `end_reason = 'compression'` and a child with the same source, and the same `created_source` where both rows have one (the earliest such child; not marked `_branched_from` or `_reset_from` in `model_config`) | The older rotation form of compression: the child is folded into the parent's Session. One Session with the first row's ID, one more segment per row, messages concatenated and counted once. Tokens and cost are summed over the rows, `end_reason` is the last row's. A delegate of a folded row names the first row as its parent. |
| Messages with `compacted = 1` (`active = 0`) | In-place compaction: one more segment per summary row (`_compressed_summary = 1`), at least one. |
| A compaction summary: `_compressed_summary = 1`, or content starting `[CONTEXT COMPACTION` | Not an input, in any role. An archived `compacted = 1` copy of an ordinary message is not a summary; it folds into its live copy by `message_uid`. |
| Rows sharing a `message_uid` in one Session | One message. The `active = 1` copy wins, else the earliest row. A database without `message_uid` is not deduplicated. |
| `active = 0` and `compacted = 0` rows (rewound) | Kept: the turn happened. |
| Input responder | `created_source` first, then `source`, ignoring unrecognized values: `cli`, `tui`, `desktop`, `gui`, `acp` and the chat platforms (`telegram`, `discord`, `slack`, ...) → `human`; `cron`, `scheduled`, `batch`, `webhook` → `automated`; `subagent` → `orchestrator`. `local`, `oneshot`, `tool`, `kanban`, `api-server` and anything else → `unknown`. |
| First `user` message that is not a Hermes notification (below) | The Assignment, with the input responder (`orchestrator` when it starts with a configured prefix, below). |
| A Hermes notification ahead of every other `user` row | A kickoff. If an assistant row follows before any prompt, the agent acted on it: the kickoff is the Assignment, responder `automated`, and starts the first turn; the person's first row is then an `answer` or `follow_up`. Otherwise it is not an input and leaves no turn. |
| A `user` message that starts, after leading whitespace, with one of the source's `orchestrator_prefixes` (ADR-0043) | Responder `orchestrator` instead of the input responder, for the Assignment, a later input or a steer. Hermes notifications stay `automated`. |
| Later `user` message with `display_kind = 'steer'` | A `steer`, responder `human`. It does not end the turn. |
| Later `user` message with `display_kind` `hidden`, `internal_notification`, `process_complete` or `async_delegation_complete` | Hermes's own notification: a `follow_up` with responder `automated`. It ends the turn and starts a new one, but never answers a plain-text ask. The next input that is not a notification answers every plain-text ask still waiting, including asks the agent made after a notification woke it. |
| Any other later `user` message | An `answer` after a plain-text ask, else a `follow_up`, with the input responder. |
| `[Command interrupted]`, `[Tool execution cancelled` or `Operation interrupted:` anywhere in a tool result (results are usually JSON), a message starting with either of the last two, or an assistant row whose `display_metadata` has `interrupted: true` | An `interrupt` with responder `unknown`: the public code does not say whether a person or the agent's own watchdog raised it. It does not end the turn, because the agent keeps running to its Stop. |
| `clarify` call (also inside a deferred `tool_call`) and its result | A structured Ask hashing each question with its `choices`. Result `status: answered` → the input responder, `answered_at` = result time, plus an `answer` Intervention that starts a new turn; `skipped` or `unanswered` → responder `unknown`, unanswered, the turn goes on. A call with no result is an unanswered Ask. |
| Last assistant message without tool calls before each Stop | A plain-text Ask when `classify.plain_text_ask` says so. |
| Tool result containing `Command required approval (...) and was approved by the user` | A permission request: approved, `human`. |
| Tool result containing `BLOCKED: User denied` | Denied, `human`. |
| Any other `BLOCKED:` (timed out, transport failed, background task) | Outcome `unknown`, responder `unknown`. |
| `Command was flagged (...) and auto-approved by ...` | Approved. `automated` for an allowlist entry or an earlier saved or session approval, `unknown` for smart approval. |
| `pending_approval` results | Not recorded: the decision shows up in the rerun. |
| Permission `tool` | The tool-result row's `tool_name`; when that is `tool_call` or empty and the assistant call held one inner call, the inner call's name. Only the `approval`, `error` and `message` fields of a JSON result are searched, not the command's `output`. |
| Tool-result rows | Counted per turn (`tool_name` is the only per-call evidence; `sessions.tool_names` is a hash of the tool list). |
| Turn waits | An assistant row with tool calls issues them (a deferred `tool_call` issues one call, id from the entry). An assistant row without tool calls is final model output, so a later assistant row with no input before it (a cron delivery appended to a chat session) adds no inference. A steer is an input. The `tool` row with that `tool_call_id` returns it. `delegate_task` and `clarify` calls are excluded, and so is a result showing a person approved or denied the command, or the approval timed out waiting for one (the `BLOCKED:` results above). An approval a rule or a model made adds no human time and counts. An interrupt row that isn't a tool result abandons the calls still waiting. Fixture: `tests/test_turn_waits.py`. |
| `actual_cost_usd`, else `estimated_cost_usd` | The Session's cost: a lifetime total (ADR-0026). |
| `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens` | Tokens. `reasoning_tokens` has no field. |
| `git_repo_root`, else `cwd`; `git_branch` | Repository identity and branch hash. `HEAD` is not a branch. |
| PR URLs in any message; a `terminal` call posting with `gh`; git output in a `terminal` result | PR refs, GitHub posts, commit SHAs. |
| Errors | Always 0: the schema has no error flag. |

Not verified against real Hermes data (public source only): that `source = 'local'` with no `created_source` never carries a person, so it maps to `unknown`; that a rotation child starts with its own zero counters, so summing cost and tokens along the chain does not double count; that a deferred call's tool-result row keeps `tool_name = 'tool_call'` or the inner name (both are handled); the wording of `outcome` values for `clarify`; and the end of a delegate's `user` message being the orchestrator's task. Rotation children are recognized by `end_reason = 'compression'` and source equality, since the current Hermes compresses in place.

## Stop-reason labeler sessions (ADR-0045)

`label` forks a session in its own harness without saving the fork, so a labeler run normally leaves no transcript. In case a harness saves one anyway, every labeler prompt starts with `[aam-stop-label]`, and both collectors drop the whole file:

| Source | A labeler fork is a file where |
| --- | --- |
| Claude Code | any prompt line's text starts with the marker (tool results are not prompts). |
| Codex | any `user_message` event or user `message` response item starts with the marker. |

A fork copies its parent's history, so dropping the file loses nothing: the parent is still read from its own file.

To fork a session, `label` reads only its ID, its working directory and its model (`resume_target()` in each source module):
- **Claude Code:** the transcript's last `cwd`, and the last assistant `message.model` other than `<synthetic>`.
- **Codex:** `cwd` and `model` from `session_meta` and `turn_context`. Codex's public source writes `model` in `turn_context`; no fixture holds it yet, so without it the harness default is used.
