# Deferred work

These are items the design has deliberately left for later. None of them is an open design question that blocks implementation.

- **Codex and Cursor details.** Native-ID joins, responder fields and permission records are unverified. They stay `unknown` until fixtures show otherwise. The Cursor transcript format is an assumed one (`tests/fixtures/cursor_agent/README.md`).
- **More stop-reason labeling** (ADR-0045). The first slice labels why human-assigned Session trees stop, by asking each Claude Code or Codex session's own harness in an unsaved fork. Not yet done:
  - Hermes, which can't fork without saving a visible session;
  - Cursor;
  - T3 Code threads with no provider transcript;
  - trees on member hosts, where the session lives on that host.
- **Unverified for stop-reason labeling:**
  - whether `--resume --fork-session` (Claude Code) and `exec fork --ephemeral` (Codex) also write nothing. A fresh `--no-session-persistence` or `--ephemeral` run was checked and writes nothing. The collectors drop a saved fork anyway;
  - Codex's `turn_context.model`;
  - the real prompt-cache hit rate. `label` stores the cache-read tokens, so it can be measured.
- **Fuzzy matching** of repeat asks and recurring decisions (ADR-0025).
- **Spreading cost across days** using per-turn usage (ADR-0026).
- **Sources not yet surveyed:** opencode, Gemini/Antigravity, Hermes inside WSL (ADR-0014).
- **The T3 job gateway database** (ADR-0042). `docs/sources.md` has no notes on its format, and no real database may be read to learn it. PR linking by branch uses the Claude Code `gitBranch` and the T3 Code thread branch.

## Unverified against real data

v1 settled the event-extraction rules next to synthetic fixtures (`docs/extraction.md`). The fixtures follow each tool's public source code or public write-ups, because no real transcript or database may be read to build them. These assumptions should be checked on a real host by its owner, and each fix should ship with an updated fixture and golden:

- **T3 Code:** whether `user_input` request payloads ever carry `questions`.
- **Hermes:** whether `source = 'local'` without `created_source` means a human (v1 says `unknown`), who raises interrupts, and the older rotation-compression form.
- **Codex:** the paginated-history item fields and the injected-context rule.
- **Cursor:** the whole format (see above). It has no per-line timestamps, so its active agent time is 0.
- **GitHub:** the GraphQL response shapes. A PR's nested lists are read up to 100 items each, and a note goes to the log when one is cut short.

## Checked on a real host

The first real-data run (2026-12-01, one Linux host) checked these. Each fix shipped with a synthetic fixture and golden only.

- **Claude Code:** `permissionDecision` does sit on the tool-result line, with `source` `config`, `user_temporary`, `user_reject` or `user_abort`. `toolDenialKind` was wrong: it sits on the line's top level (values `permission-rule`, `automode-blocked`), where `toolUseResult` is a string. The reader now looks there first. Whether an `automode-blocked` denial should be `automated` rather than `unknown` is open, like Hermes smart approval: both are a model deciding, not a rule or a person.
- **Claude Code:** T3-driven `AskUserQuestion` results carry `permissionDecision.source` too (`user_temporary`, `user_abort`). The reader took the ask branch before reading it and called every T3 answer `unknown`; a `user_*` source now makes the answer `human` under any entrypoint.

- **T3 Code:** no field records who resolved a runtime request, so its responder stays `unknown`. `run_interrupt_request` turn items are now read: their `message` tells "Stopped by user" from "Stopped by an agent". `createdBy`, `creationSource` and `inputIntent` are on every `user_message` item, as v1 assumed; `creationSource` now backs up a missing `createdBy`.
- **T3 Code:** `user_input` `answers` is keyed by question ID. The `antigravity` driver uses generic IDs (`q1`, `q1_other`), so those asks are now recorded without a hash and no longer make up a recurring decision (ADR-0044).
- **Hermes:** "Hermes records no steering" was wrong. A person's steer is a `user` row with `display_kind = 'steer'`, now a human `steer`.
- **Hermes:** "every later `user` row is a person" was wrong. Rows with `display_kind` `hidden`, `internal_notification`, `process_complete` or `async_delegation_complete` are Hermes notifications, now `automated` follow-ups. Compaction summaries also appear as content starting `[CONTEXT COMPACTION`, and are not inputs. Which of these notifications an orchestrator rather than Hermes itself raises is not known; all four map to `automated`.
- **Hermes:** "a desktop Assignment is a person" was wrong. Orchestrator briefs arrive through the desktop surface too. A host's owner now lists their orchestrator's opening phrases as `orchestrator_prefixes` (ADR-0043); without the list, such briefs still count as `human`.
- **Hermes:** cron sessions that end `startup_orphan_reap` or `cron_suppressed` often have no messages and no tool calls. They are empty Session trees, so tree counts and per-tree ratios leave them out and item 10 still counts their end reasons (`docs/metrics.md`).
