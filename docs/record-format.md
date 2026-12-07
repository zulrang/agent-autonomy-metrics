# Record format (schema version 3)

A batch file (`<destination_dir>/<host_label>/<YYYY-MM-DD>.jsonl`, ADR-0019) holds one JSON object per line. Every line has `record` (its type) and `schema_version` (ADR-0038). Collectors write version 3. The merge also reads versions 1 and 2. Version 2 differs from 1 in that a structured ask may have no `text_hash` (ADR-0044). Version 3 differs from 2 in that a turn carries `inference_seconds` and `tool_seconds` (ADR-0046). The code that writes and reads these lines is `agent_autonomy_metrics/records.py`, and the types it validates against are in `agent_autonomy_metrics/model.py`.

No record holds conversation text, a raw path, a branch name, a hostname or a GitHub login (ADR-0012, ADR-0029).

## `session`

The latest known state of one contributing record of a Session. Natural key: `host_label`, `source`, `source_label` (the config label, such as a Hermes profile), and `native_id`.

| Field | Meaning |
| --- | --- |
| `collected_at` | When this snapshot was taken. The merge keeps the latest. |
| `privacy_level` | `metadata` or `counts-only`. At `counts-only`, `events`, `turns`, `gh_posts`, `commit_shas` and `branch_hash` are empty. |
| `salt_epoch` | A short, non-reversible name for the salt, so hashes are compared only within one recurrence epoch. |
| `repository` | `owner/name`, or `h:<keyed hash of the working directory>` (ADR-0029). |
| `branch_hash` | Keyed hash of the git branch, for PR linking (ADR-0016). |
| `role` | `root`, `delegate`, `subagent` or `unknown` (ADR-0023). |
| `parent`, `continues` | Links to the parent Session (delegates and subagents) or the resumed Session (continuations, ADR-0032). |
| `provider_ref` | On a T3 Code thread, the provider transcript it joins (ADR-0009). |
| `segments` | 1 plus the number of in-place compactions. |
| `cost_usd`, `tokens` | The Session's latest totals (ADR-0026). |
| `pr_refs` | `owner/name#n` for every PR URL seen in the transcript. |
| `commit_shas` | Commit SHAs seen in git command output, for head-SHA linking. |
| `gh_posts` | GitHub posting calls seen in the transcript: time, target PR, and the comments or reviews they returned, as `<comment kind>:<id>`, because each kind numbers its IDs separately (ADR-0015). |
| `events` | Interaction events in time order (ADR-0011). See below. |
| `turns` | Turn start and end, tool calls, per-turn tokens when the source reports them, and the turn's waits. See below. |
| `summary` | Counters that survive `counts-only`. Keys are `<kind>.<responder>`. |

Event kinds:

- `assignment`: `responder`.
- `intervention`: `intervention` (`answer`, `steer`, `interrupt`, `follow_up`) and `responder`.
- `ask`: `ask_type` (`structured` or `plain_text`), `text_hash` (null on a structured ask with nothing that names its question, and then `length` is 0, ADR-0044), `length`, `classifier_version` (plain-text asks only), `responder` (who answered) and `answered_at`.
- `permission_request`: `tool`, `outcome` (`approved`, `denied`, `unknown`), `responder` (who decided) and `decided_at`. A permission decision is an Intervention. It is recorded once, here.

Turn waits (version 3): `inference_seconds` is the time the turn spent waiting on model inference and `tool_seconds` the time it spent waiting on tools to run, in seconds rounded down to the millisecond. Together they never exceed the turn's length. They are both `null` when the source cannot time the turn (Cursor, T3 Code's own projection turns, and every record written before version 3); exactly one being `null` is invalid. A version 1 or 2 line has neither field and decodes with no waits. How a source computes them is in `docs/extraction.md`, and why in ADR-0046.

## `pr`

One PR from the GitHub source. Natural key: `owner/name#n`. Holds `state`, timestamps, `head_branch_hash`, `head_sha`, `comments` (ID, kind, time, review state, whether a bot or Bugbot posted it, and the agent marker with its agent id) and `findings` (Bugbot bug ID, severity, outcome and fix time).

## `run`

One per collector run (a **run record**): which sources it read, whether each succeeded, and the window it covered (`since` to `collected_at`). A failed source records only the exception type, because messages can hold local paths. Coverage is computed from these records.

## Same-day reruns

A second run on the same date replaces that date's batch. Records the earlier run wrote and the later run didn't collect again are carried into the new file, so a short lookback run never erases a backfill written earlier that day.

## The merged SQLite store

`merge` rebuilds `<state_dir>/merged.sqlite` from every batch. It is disposable. Tables:

| Table | One row per |
| --- | --- |
| `sessions` | Session, after joining contributing records. Includes `tree_key`, `is_orchestrator` and the counters. `tree_key` is the Session reached by following `parent` (else `continues`) links up. If those links loop, the loop's smallest Session key is the tree's root, so the loop and every Session below it form one tree. The links themselves are kept as recorded. |
| `session_counts` | Counter (`family`, `kind`, `responder`, `n`) of a Session. |
| `events` | Interaction event. |
| `turns` | Turn, with nullable `inference_seconds` and `tool_seconds` (ADR-0046). |
| `prs`, `findings`, `comments` | PR, Bugbot finding, and PR comment or review with its attribution (ADR-0015). |
| `links` | PR to Session tree link with its link method (ADR-0016). |

A comment's attribution (ADR-0015) is `agent` with evidence `marker`, `returned_id` (a transcript holds the comment's ID from a posting call's output) or `posting_call`, else `human (inferred)`. A posting call for a PR vouches for at most one comment: the earliest comment created within five minutes after it that has no other evidence. A human reply nearby therefore stays `human (inferred)`, and the human share stays an upper bound.
| `runs` | Source within a run record. |

When a T3 Code thread joins a provider transcript, T3 Code supplies the Assignment and Interventions, and structured Asks when it recorded any. The transcript supplies permission decisions when it recorded any, because `permissionDecision.source` tells a rule from a person. It also supplies turns, tokens, cost, plain-text Asks and linking evidence. A transcript's plain-text Ask takes its responder from T3 Code's first answer or follow-up after it, passing over Assignments and steers and stopping at an interrupt, because the transcript can't say who answered (ADR-0009, ADR-0010).
