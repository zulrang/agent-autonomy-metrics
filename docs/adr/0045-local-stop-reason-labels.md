---
status: accepted
decided: LLM labeling approved by Roger on 2026-12-02, limited to a local model on the central host, nothing leaving the machine, labels-only storage and household sessions excluded; details by the implementing agent; owner reviews at merge
---
# Stop reasons may be labeled by a local model

This amends ADR-0013, which left open whether LLM labeling is ever allowed, and the config schema in ADR-0030.

The ten v1 items count how often a human steps in, but not why a piece of work ended. A deterministic rule can't tell "done" from "gave up" or "waiting for a token" in an agent's last message; the plain-text ask classifier (ADR-0013) is already the limit of what fixed rules read reliably, so this one question goes to a model. Its accuracy is measured, not assumed: see the evaluation set below.

## Decision

Labeling is allowed under these limits, and is opt-in and off by default:

- **Local model, central host only.** The model is served on the central host through an OpenAI-compatible HTTP endpoint (Ollama, llama.cpp server). The config refuses an endpoint whose host is not `localhost` or a loopback IP literal. Before each request the client checks that the host still resolves only to loopback addresses. It ignores proxy settings from the environment and refuses redirects, so the request can't be routed off the machine. `labeling.enabled` on any host other than the central host is a config error, and `label` refuses to run there.
- **Text is read at label time and kept in memory.** `label` re-reads the stop's text from this host's own source stores, as `explain` does (ADR-0028), without the SQLite copy fallback. Errors from the endpoint are reported by status code or exception type only, never by message, because a message can quote what the server sent. Text, prompts and model replies are never written to a batch, a log, the report or any file. The terminal gets counts only. Batches stay metadata-only (ADR-0012).
- **Only labels are stored:** `(tree_key, labeler_version, reason, model, labeled_at)`. The owning store is `<state_dir>/labels.sqlite`, because `merged.sqlite` is rebuilt from batches on every merge (ADR-0019). Each merge copies the labels into a `stop_labels` table in `merged.sqlite`, and `label` refreshes that copy after a run. Deleting `labels.sqlite` deletes the labels; nothing else holds them.
- **Household sessions are excluded.** `labeling.exclude_source_labels` lists source labels whose trees are never read or sent. A tree is skipped if any record joined into any of its Sessions has such a label, so a T3 Code instance's label still counts when its threads are joined to a transcript. The `sessions` table of `merged.sqlite` therefore keeps every contributing record's label in `contributing_source_labels` (a JSON list).
- **What is labeled:** each Session tree whose root a human assigned, collected on the central host itself (only its text is here), with no label at the current `LABELER_VERSION`, and whose last Session ended at least 12 hours ago. Newest first, at most `max_trees_per_run` model calls per run. The stop is the end of the tree's latest-ending top-level Session (its root or a continuation, ADR-0032).
- **What the model sees:** the last three agent messages with text before the stop (the last 1500 characters of each), and the first user-side message after the stop, if any (its first 800 characters).
- **Labels:** `done`, `blocked_on_human`, `blocked_on_credential`, `gave_up`, `wrong_direction`, `tool_failure`, `other`. A reply that is not exactly one label (after removing a reasoning block, quotes and a final period) is stored as `other` and counted as invalid in the run's output.
- **Versioned like a classifier.** `LABELER_VERSION` (in `agent_autonomy_metrics/stop_reasons.py`) changes whenever the prompt, the context or the parsing changes. The report uses only labels at the current version. The model name is stored with each label; changing the model does not relabel trees already labeled at this version.
- **Measured on a fixed set.** `tests/fixtures/stop_reasons/eval_v1.json` holds 14 synthetic trees, two per label. `label-eval` runs them against the configured endpoint and prints accuracy per class. The set is never edited in place; a new version is a new file.
- **First text readers:** Claude Code (which also covers Claude Code sessions driven by T3 Code, whose transcript is the joined Session's primary record), Codex and Hermes. Trees whose stop is in T3 Code alone or Cursor are skipped and counted.

The config keeps `config_version: 1`. The `labeling` block is optional and every existing config parses with the same meaning, as with ADR-0039 and ADR-0043. The batch record format is unchanged.

## Consequences

- Item 11 of the report, "Why Session trees stop", appears only when labels exist: per week (tree start) and per source, `labeled` (n) and `stop.<reason>` counts.
- Trees collected on member hosts are never labeled, because their text is not on the central host and must not be copied there.
- Labels are an estimate whose quality depends on the model. `label-eval` accuracy should be read before trusting them, and rerun whenever the model changes.
- `tests/test_privacy_guard.py` runs collect, merge, label and report end to end against a fake endpoint, and fails if any sentinel text from a transcript or the model's reply reaches any file written or the terminal.
