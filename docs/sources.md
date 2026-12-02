# Source notes

Facts about each source's on-disk format that shape the collector. These describe the public tools, not anyone's data. Design decisions live in `docs/adr/`; this file only records what the sources look like.

## Rules that apply to every source

- **SQLite is opened read-only by URI**: `file:<path>?mode=ro`, with forward slashes on Windows. Some databases (seen with Codex on macOS) refuse `mode=ro` when no `-shm` file exists. `mode=ro&immutable=1` opens them but can read torn data while the app is writing. Copying the database plus its `-wal` file to a temp directory and reading the copy is safe.
- **Select columns by name, never by position.** Column order differs between Hermes profiles, and T3 Code migration levels differ between hosts.
- **Normalize every timestamp to UTC at read time.** Sources disagree on format: Hermes uses epoch seconds (float), T3 Code uses ISO-8601 UTC, Codex uses epoch seconds, Cursor uses epoch milliseconds, Claude Code uses ISO-8601.
- **Parse JSON objects, not raw lines**, so CRLF line endings on Windows don't break parsing.
- **The host label always comes from config.** Machine hostnames are unstable (macOS returns a `.local` name) and are private.

## Platform notes

- **Windows**: Some Claude Code transcript paths are longer than 260 characters. When long paths are disabled, a plain `open()` fails but a `\\?\`-prefixed absolute path works. `python` on PATH can resolve to the Microsoft Store stub, so the scheduled task should call a fixed interpreter path.
- **macOS**: The system Python is 3.9, so `tomllib` (3.11+) is not available.

## Hermes Agent: `state.db` (one per profile)

- The `sessions` table includes `end_reason`, `rewind_count`, `parent_session_id`, `tool_names`, and token and cost columns.
- `parent_session_id` alone does not mean a delegate. **This is version-sensitive; checked against current Hermes; older databases may differ.**
  - Delegation children have `source = 'subagent'` (and `created_source = 'subagent'`).
  - Current Hermes compresses context **in place**: the session keeps its ID, and older messages get `compacted = 1` and `active = 0`. No child session is created.
  - Other children share the parent's interactive source (desktop, TUI, CLI) and carry no compaction marker. These are resumed or forked conversations, not delegation.
  - `end_reason` does not separate these cases; parents of children usually have it NULL.
- Session cost is a lifetime total, so cost for a given day needs either snapshot diffs or per-turn usage.
- Messages must be deduplicated on `message_uid`, because compaction keeps inactive copies.
- Deferred tools appear wrapped as `tool_call` in assistant tool calls. Count tool use from the `tool_name` on tool-result rows instead.
- `messages.display_kind` marks `user` rows that are not a person's typed input: `steer` (a person steering a running agent) and Hermes notifications (`hidden`, `internal_notification`, `process_complete`, `async_delegation_complete`). Compaction summaries start `[CONTEXT COMPACTION`.
- Approval outcomes exist only as free text inside tool results.
- PR links appear only as URLs in message text.
- Fully backfillable for 30 days.

## T3 Code: `statev2.sqlite`

- The projection tables are durable and backfillable. `orchestration_events` is pruned by idle compaction, roughly every few hours, so it is neither a backfill source nor needed by any metric.
- User messages carry `inputIntent` (`turn_start`, `queued_turn`, `steer`) and `createdBy` (user or agent).
- `runtime_requests` have a kind (`command` is an approval, `user_input` is a question) and a decision (`accept` or `decline`).
- `projection_subagents` records the origin of each subagent. `provider_turns` carries per-turn token usage.
- The thread payload includes `branch` and `worktreePath`.
- `orchestration_v2_projection_provider_threads.payload_json` holds `nativeThreadRef: {driver, nativeId}`. For Claude Code, `nativeId` equals the transcript's `sessionId` (its JSONL file name). The same ID also appears in `run_attempts.payload_json.nativeThreadId` and `context_transfers.providerThreadRef.nativeId`. The `provider_thread_id` column is a T3-internal string and does **not** match.
- Pull requests are in the thread payload (`pullRequests[]`); migration 064 moved them out of the v1 `projection_thread_pull_requests` table.
- The `projection_runs` table was added recently, so on older data run-level durations cover less history than turn items do.
- The legacy v1 `state.sqlite` is frozen and is not a source.

## Claude Code: `~/.claude/projects/**.jsonl`

- One JSON object per line. Every line carries `gitBranch` and `entrypoint` (`t3-code` or `cli`).
- User lines may carry `promptSource` (seen: `sdk`, `typed`, `system`, `suggestion_accepted`), `turnOrigin` (seen: `sdk`, `task_notification`, `scheduled`, `peer`, `human`) and `origin.kind` (seen: `human`, `peer`, `task-notification`). Under T3 every prompt arrives as `sdk`. These fields are undocumented and recent, so a missing field means unknown. `isMeta: true` marks injected meta lines.
- Permission outcomes appear as `permissionDecision {decision, source, reasonType, grantScope?}`. Seen sources: `config` (a rule or permission mode auto-accepted the request), `user_temporary` (a human grant), `user_reject` and `user_abort`. Denials carry `toolDenialKind` on the line's top level (seen: `permission-rule`, `automode-blocked`), where `toolUseResult` is a plain string. A person's denial also shows the `[Request interrupted by user` text.
- Sidechain/subagent transcripts, compaction boundaries, and cost and duration fields are present.
- Fully backfillable.

## Codex: `~/.codex/sessions/**.jsonl`

- Epoch-second timestamps.
- Native session IDs, who supplied each input, and permission records have not been verified. Treat them as unknown until fixtures show otherwise.
- Some companion SQLite files need the copy-then-read fallback described above.

## Cursor

- Agent transcripts are JSONL under `~/.cursor/projects/*/agent-transcripts/`.
- IDE chat state lives in `state.vscdb` (`cursorDiskKV`, `composerData` / `bubbleId` keys). It can grow to gigabytes.
- Epoch-millisecond timestamps.

## GitHub PR reviews (read-only, via `gh`)

- **Cursor Bugbot** posts as `cursor[bot]` (REST type Bot; GraphQL login `cursor`, `__typename` Bot). Logins are normalized to the REST form.
  - Bugbot reviews contain `<!-- BUGBOT_REVIEW -->`. Each inline finding has a `### <title>` heading, `**<Low|Medium|High> Severity**`, and `<!-- BUGBOT_BUG_ID: <uuid> -->`.
  - The same app also opens PRs for Cursor background agents. Detect Bugbot findings by these markers, not by login.
- **Thread resolution** comes from GraphQL `reviewThreads.isResolved`. Agent replies of the form "Fixed in `<sha>`" show whether a finding was fixed or dismissed, and how long the fix took.
- **The author login cannot tell a human from an agent.** Agents that post through `gh` use the owner's token, so their comments and reviews appear under the owner's login.
- **Linking a PR to a session**: match the full PR URL (`/pull/<n>` not followed by another digit), with the PR's head branch or head SHA as fallbacks. Branch evidence exists in Claude Code (`gitBranch`) and the T3 Code thread payload. Hermes has only URLs in message text.
- **Cost**: GraphQL with aliased batches of about 20 PRs per query costs only a handful of calls a day.
