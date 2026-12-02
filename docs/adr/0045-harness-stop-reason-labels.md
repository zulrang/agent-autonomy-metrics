---
status: accepted
decided: stop-reason labeling approved by Roger on 2026-12-02, first as a local model, then redesigned the same day at his direction to use each session's own harness and model; opt-in; the same provider only; household excluded; labels-only storage; details by the implementing agent; owner reviews at merge
---
# Stop reasons are labeled by each session's own harness

This amends ADR-0013, which left open whether LLM labeling is ever allowed, and the config schema in ADR-0030.

The ten v1 items count how often a human steps in, but not why a piece of work ended. Fixed rules can't tell "done" from "gave up" or "waiting for a token" in an agent's last message. The plain-text ask classifier (ADR-0013) is already the limit of what fixed rules read reliably, so this one question goes to a model, and its accuracy is measured on a fixed set (below).

The model that ran the session is the obvious one to ask. Its harness already holds the conversation, it already sent that conversation to its provider, and a request soon after the last turn can reuse the provider's prompt cache.

## Decision

Labeling is allowed under these limits, and is opt-in and off by default:

- **The session's own harness and model.** `label` asks the harness CLI that ran the stop's session to fork that session and answer one fixed question. It passes the model the session used, read from the transcript. aam never reads, sends or stores session text. The prompt is fixed, and the conversation goes only to the provider that already handled it. Nothing goes to any new third party.
  - Claude Code: `claude -p --resume=<id> --fork-session --no-session-persistence --output-format json --tools "" --strict-mcp-config --permission-mode dontAsk --max-turns 1 --settings '{"disableAllHooks": true}' --model=<model> -- <prompt>`. It runs in the session's first working directory, because Claude Code files a session under the directory it started in.
  - Codex: `codex exec fork --ephemeral --json --skip-git-repo-check --ignore-user-config -c sandbox_mode="read-only" -c approval_policy="never" --model=<model> -- <id> <prompt>`.
  - These flags were checked against the installed CLIs (Claude Code 2.1.330, codex-cli 0.171.0) and their `--help`. `--max-turns` works in Claude Code but is not listed in its help.
  - On 2026-12-02, one fresh, unsaved, tool-free call per harness, with a synthetic prompt, confirmed that the flags are accepted, that the output shapes match the parsers, and that no transcript or rollout was written. Claude Code did leave an empty `~/.claude/projects/<cwd>/memory/` folder for the new working directory. A fork of a real session was not run.
  - **T3 Code** labels through the Claude Code or Codex session underneath it. A joined T3 Code Session's primary record is that transcript, so its stop is labeled by that labeler.
  - **Hermes is skipped.** Its CLI has no fork flag; `--resume` appends to the original session. Hermes does have forks (ACP `fork_session`, the gateway API's `POST /api/sessions/{id}/fork`, the `/branch` command), but each one is saved with a `_branched_from` marker and stays visible in `/resume` and `/sessions`.
  - **Cursor** is deferred.
- **Source sessions are never polluted.** The fork is never saved: Claude Code gets `--no-session-persistence`, Codex gets `--ephemeral`. So no new transcript appears in `~/.claude/projects` or `~/.codex/sessions`, nothing is appended to the original, and nothing shows in `claude --resume`, Codex's session list or T3 Code's thread list (T3 Code lists only its own threads). Some forks may be saved anyway, by a harness version that ignores these flags or by a future one. To cover that, every prompt starts with the marker `[aam-stop-label]`, and the Claude Code and Codex collectors drop any transcript holding a prompt that starts with it. A saved fork therefore never becomes a Session and never reaches a metric. `tests/test_privacy_guard.py` and `tests/test_labeling.py` prove this.
- **A measurement must not act.**
  - Claude Code gets no built-in tools and no MCP servers. `dontAsk` alone would still let allow rules in settings, or servers in `.mcp.json`, run commands.
  - Codex runs read-only, never asks for approval, and skips the user config, which holds its MCP servers. Its sandbox covers shell commands but not MCP tools.
  - Hooks are off in Claude Code, so a Stop hook that triggers `label` can't fire inside a labeler run. Every run also gets `AAM_LABELER=1` in its environment.
  - The harness's stderr is discarded, and a failure is reported by exit status or exception type only.
  - A harness that isn't installed skips only its own trees.
  - On Windows a `.cmd` shim is refused, because cmd.exe would mangle the prompt.
- **Timing.** `label` first runs an incremental `collect` and `merge`, then labels trees whose last activity falls between `max_age_minutes` (default 55) and `min_idle_minutes` (default 10) ago. `--max-age` and `--min-idle` override both. A tree that goes on after its label is labeled again at its next stop. The tool installs no schedule (ADR-0034); `docs/setup.md` has a sample timer and a Stop-hook trigger.
- **Prompt cache.** Anthropic's default cache lifetime is 5 minutes, with an optional 1 hour. The installed Claude Code reads `ENABLE_PROMPT_CACHING_1H` and `FORCE_PROMPT_CACHING_5M`, and its helper requests use 5 minutes unless 1 hour is enabled. This Claude Code session's own requests use a 1-hour lifetime, which suggests subscription sessions use 1 hour, but that is not documented.
  - A hit needs the same model, the same tool definitions and the same system prompt. Removing the tools changes the start of the prompt, so **the labeler gives up the cache match for safety**. Expect each label to pay for the session's history as uncached input. T3 Code sessions would miss anyway: T3 drives Claude Code with its own system prompt and MCP tools, which a CLI fork does not have.
  - Keeping the session's tools and relying on the instruction "do not use tools" would bring the cache back, but a model that ignores the instruction could then act. That is a choice for the owner, not a default. Every label stores the cache-read and uncached token counts, so the cost is visible either way.
  - The window trades cache against accuracy. A shorter `min_idle_minutes` catches the 5-minute cache but may label a stop while the person is still typing; the next stop relabels it.
- **Household is excluded.** `labeling.exclude_source_labels` lists source labels whose trees are never asked about. It covers any record joined into any Session of the tree, so the merged `sessions` table keeps every contributing record's label in `contributing_source_labels`.
- **What is labeled.** Trees whose root a human assigned, collected on the central host itself (the session lives here), whose stop is in a source enabled under `labeling.sources`, newest first, at most `max_trees_per_run` harness calls per run. The stop is the end of the tree's latest-ending top-level Session (its root or a continuation, ADR-0032).
- **Labels:** `done`, `blocked_on_human`, `blocked_on_credential`, `gave_up`, `wrong_direction`, `tool_failure`, `other`. A reply that is not exactly one label is stored as `other` and counted as invalid in the run's output.
- **Storage.** `<state_dir>/labels.sqlite` owns the labels, because `merged.sqlite` is rebuilt from batches on every merge (ADR-0019). Each row holds `(tree_key, labeler_version, reason, harness, model, labeled_at)`, plus the input, cache-read, cache-write and output tokens and the cost when the harness reports them. Each merge copies the labels into a `stop_labels` table, and `label` refreshes that copy. No text, prompt or reply is written to a batch, a log, the report or any file. Batches stay metadata-only (ADR-0012).
- **Versioned like a classifier.** `LABELER_VERSION` changes when the prompt or the parsing changes, and the report uses only labels at the current version.
- **Measured on a fixed set.** `tests/fixtures/stop_reasons/eval_v1.json` holds 14 synthetic trees, two per label. `label-eval --harness claude_code|codex --model M` runs each case in a fresh, unsaved, tool-free harness session in an empty temporary directory, then prints accuracy per class. Unit tests use a fake runner and need no real CLI. The set is never edited in place; a new version is a new file.

The config keeps `config_version: 1`. The `labeling` block is optional and every existing config parses with the same meaning, as with ADR-0039 and ADR-0043. The batch record format is unchanged.

## Consequences

- Item 11 of the report, "Why Session trees stop", appears only when labels exist: per week (tree start) and per source, `labeled` (n) and `stop.<reason>` counts.
- Labeling uses the same accounts and quotas as the sessions themselves: a Claude subscription's usage limits, or API spend, and the same for Codex.
- Trees from member hosts, Hermes and T3 Code threads without a transcript are not labeled.
- Labels are an estimate. Read the `label-eval` accuracy for the model in use before trusting them.
