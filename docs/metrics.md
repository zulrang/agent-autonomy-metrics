# Report items

How `report` computes the ten v1 items of ADR-0027, item 11 when stop-reason labels exist (ADR-0045), and item 12 (ADR-0046). The code is `agent_autonomy_metrics/metrics.py`. The fixture-backed golden is `tests/golden/report/`.

Every item is computed over a window (default 30 days, ending today in UTC), bucketed by week (weeks start on Monday). Each item is also split by host, source and repository. A Session-tree item takes these from the tree's root Session. A PR item takes the PR's repository, the host that read it, and the source `github`. `metrics.csv` holds every value. The HTML shows the overall weekly values, a chart of the item's headline measure, and that measure split by the `--by` dimension.

| # | Item | Bucketed by | Measures |
| --- | --- | --- | --- |
| 1 | Human Interventions per Session tree | tree start | `trees`, and per tree: `answer`, `steer`, `interrupt`, `follow_up`, `permission` (human permission decisions), `total`. The Assignment is never counted (ADR-0010). |
| 2 | Autonomous run length | run start | `runs`, median and p90 of wall-clock and of active agent time, median turns and tool calls |
| 3 | Human latency | when the human responded | `waits`, median and p90 seconds |
| 4 | Asks and permission requests by responder | tree start | `ask.<responder>`, `ask.<type>.<responder>`, `permission.<responder>` |
| 5 | Assignments by responder | tree start | `assignment.<responder>` of the tree's root Session |
| 6 | Top recurring decisions | whole window | the 10 ask hashes seen in the most Session trees of one repository, within one recurrence epoch, plus the count of repeat asks. Trees with no known repository count toward repeat asks only. An ask without a hash (ADR-0044) is neither. |
| 7 | Bugbot findings | finding time | `findings`, `severity.<level>`, `outcome.<fixed/dismissed/open>`, median time to fix |
| 8 | Human share of PR comments | comment time | `comments`, `human_inferred`, `agent`, `human_share_upper_bound`, `coverage` |
| 9 | Cost and tokens per Session tree | tree start (ADR-0026) | total and per-tree cost and tokens |
| 10 | Errors and end reasons | Session start | `sessions`, `errors`, `end_reason.<value>` |
| 11 | Why Session trees stop (only when labels exist) | tree start | `labeled` (n, the labeled trees) and `stop.<reason>` counts. Labels at the current labeler version only. The HTML always splits it by source. See below. |
| 12 | Inference and tool waits | turn start | `turns`, `timed_turns`, `inference_seconds`, `tool_seconds`, `inference_share`. The headline chart is `inference_share`. See below. |

An empty Session tree (no Session in it recorded an input, an event, a turn or a tool call) is left out of every tree count and per-tree ratio: items 1, 4, 5, 9 and 11. Its Sessions still count in item 10, so their end reasons stay visible. Hermes leaves such sessions behind for cron jobs, ending `startup_orphan_reap` or `cron_suppressed`.

Medians are the usual median. p90 is the nearest-rank 90th percentile, so it is always an observed value.

## Autonomous runs and human latency (ADR-0024)

Within one Session tree, events and turns from all its Sessions are read in time order.

- A run starts at a human input: the tree's first Assignment when a human gave it, or a human Intervention. A steer starts a run when none is open, but resolves no Stop.
- A run ends at the next Stop that only a human resolved:
  - before a human `answer` or `follow_up`, or a later human Assignment (a resumed or forked conversation, ADR-0032): the end of the last turn before that input, or the run's own start when no turn ended inside it;
  - at a human permission decision: the time of the request;
  - at a human `interrupt`: the interrupt itself. The next human input starts the next run.
- Stops an orchestrator or a rule resolved, and steers, don't end a run. A tree that an orchestrator assigned has no run until a human first steps in.
- The last run of a tree ends at the end of its last turn. A run with no time and no turns is not counted.
- Active agent time is the part of the tree's turns that falls inside the run. A turn's count and its tool calls go to the first run whose span holds the turn's start, bounds included, so a turn split by a mid-turn Stop counts once and a zero-length turn (Cursor records only those) still lands in a run.
- Human latency is the time from a human-resolved Stop to the human's input. Interrupts add no latency, and a wait never starts before the end of the last run or interrupt, so no time counts both as run time and as human latency. When a source doesn't record when a permission decision was made (Claude Code), the decision counts as immediate.

Trees collected at the `counts-only` privacy level have no events or turns, so they count toward items 1, 4, 5, 9 and 10 but not 2, 3 and 6. In item 4, a joined T3 Code Session collected at `counts-only` reports its transcript's plain-text asks with responder `unknown`, because learning the responder from T3 Code's next input needs the events.

## Inference and tool waits (ADR-0046)

Item 12 answers how much of the agents' working time goes to waiting on model inference rather than on tools. Each turn is bucketed by its start week, and its host, source and repository are those of the turn's Session tree root, as for the other tree items. A Session's turns therefore count under its tree's root, so a delegate's or subagent's turns land in the root's source and repository.

- `turns` counts every turn in the window. `timed_turns` counts those a source could time. A turn with no waits (Cursor, T3 Code's own projection turns, and records written before schema version 3) is in `turns` only, and adds nothing to the sums. Never zero, so an untimed turn can't pull the share down.
- `inference_seconds` and `tool_seconds` are the sums over the timed turns.
- `inference_share` is `inference_seconds / (inference_seconds + tool_seconds)`, and is blank when both are zero.
- Within a turn, inference is the time from an input to the model (turn start, tool result, notification, steer) to its output or tool call, and output nobody asked for after a finished reply adds none, and a tool wait is the wall-clock span of a batch of overlapping calls, counted once. A batch that included a delegation to another agent, a structured ask, or a call a person held open at a permission prompt adds nothing, and neither does a call that never returned. The rules per source are in `docs/extraction.md`.
- The share is of the time the sources could attribute to one side. Time a person held a call open, time spent in delegates (which their own Sessions' turns carry) and untimed turns are in neither sum, so the two sums are not the turns' whole active time.
- A Session collected at `counts-only` has no turns (ADR-0012), so it has no part in item 12. A tree with no turns has no rows. The tree-emptiness rule above never applies, because a tree with a turn is not empty.
- A store merged before schema version 3 has no wait columns, and reads as all turns untimed until `merge` rebuilds it.

## Coverage (ADR-0015, ADR-0036)

The expected (host, source) pairs are a host's own enabled sources, and on the central host also every pulled host's `expected_sources`. A pair covers a day when a run record shows that source read successfully over a window holding that day. Coverage is the share of expected pair-days covered. It is printed beside the human share of PR comments, which is an upper bound because missing transcripts can only turn agent comments into `human (inferred)`.

## `explain`

`explain <hash>` re-reads this host's own enabled sources with this host's salt and prints the text of any ask whose hash matches. It prints to the terminal only and writes nothing (ADR-0028). It never uses the SQLite copy fallback, because a copy of a conversation database would put its text on disk; a database that refuses a read-only open is skipped with a note. On a member host it also prints the stale-pull warning when one applies (ADR-0040).

## Stop reasons (ADR-0045)

`label` runs on the central host, only when `labeling.enabled` is set, and starts with `collect` and `merge`. It picks Session trees that meet all of these:
- a human assigned the root;
- the tree was collected on the central host itself;
- the stop is in a source enabled under `labeling.sources`;
- no record joined into the tree has a source label in `labeling.exclude_source_labels`;
- the last activity is between `min_idle_minutes` and `max_age_minutes` old;
- there is no label at the current labeler version made after that activity.

The stop is the end of the tree's latest-ending top-level Session (the root or a continuation). `label` asks that Session's own harness (Claude Code or Codex) to fork it without saving the fork, using the model the session used. It sends one fixed question asking for one of `done`, `blocked_on_human`, `blocked_on_credential`, `gave_up`, `wrong_direction`, `tool_failure` or `other`. aam never reads or sends the session's text.
- A reply that is not one label is stored as `other` and counted as invalid.
- A failed harness call leaves the tree unlabeled for the next run.
- Each label row holds `(tree_key, labeler_version, reason, harness, model, labeled_at)` and the token and cost counts the harness reported. It is stored in `<state_dir>/labels.sqlite`, and each merge copies it into the `stop_labels` table of `merged.sqlite`.

`label-eval` runs the 14 synthetic cases in `tests/fixtures/stop_reasons/eval_v1.json` through a chosen harness and model, each in a fresh, unsaved, tool-free session, and prints accuracy per class. Run it before trusting the labels and after every model change.
