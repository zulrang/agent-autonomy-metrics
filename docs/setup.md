# Setup

The collector, merge and reports are one stdlib-only Python package (ADR-0001, ADR-0022). Python 3.9 or newer is enough, with nothing to install.

## Install on each host

1. Copy this repository (or just `aam.py` and the `agent_autonomy_metrics/` folder) to a fixed place, such as `~/agent-autonomy-metrics/app`.
2. Copy the example config that fits the host from `examples/` to the OS's config location, and edit it:
   - Linux: `~/.config/agent-autonomy-metrics/config.json`
   - macOS: `~/Library/Application Support/agent-autonomy-metrics/config.json`
   - Windows: `%APPDATA%\agent-autonomy-metrics\config.json`

   Or pass `--config PATH` to every command.
3. Pick a generic `host_label` such as `workstation-a`. Never use the machine's hostname.
4. Set `isolated` (ADR-0039):
   - `true` for a host whose data must never leave it, such as an employer laptop.
   - `false` for every other host. The central host is the one with a `pull` section, and the rest are member hosts.

Unknown keys are errors, except `_comment`, so a typo can't silently turn a source off.

### Hermes sessions driven by another agent

When an orchestrating agent writes into Hermes sessions, list the phrases its briefs and relays start with as `orchestrator_prefixes` on that `hermes` source (ADR-0043). A `user` row starting with one of them counts as the orchestrator's input, not a person's. Matching is case-sensitive and ignores leading whitespace. The list is empty by default.

For example, a coordinating agent that opens each brief with "You're working on a task for" and each relay with "Luno, who coordinates this work" is configured like this:

```json
{"kind": "hermes", "label": "default", "path": "~/.hermes/state.db",
 "orchestrator_prefixes": ["You're working on a task for", "Luno, who coordinates this work"]}
```

Pick phrases a person wouldn't type at the start of a message, because a person's message that starts with one is counted as the orchestrator's.

### Stop-reason labels (central host, optional)

The `labeling` block turns on `label` (ADR-0045). It is off by default, and only the central host may enable it.

`label` asks the harness that ran each recently stopped session (Claude Code or Codex) to fork that session, unsaved, and say in one word why it stopped. aam sends a fixed question and never reads or sends the session's text. The conversation goes only to the provider that already handled it, under the same account. Only the label and the token counts are stored.

```json
"labeling": {
  "enabled": true,
  "sources": {"claude_code": true, "codex": true},
  "min_idle_minutes": 10,
  "max_age_minutes": 55,
  "exclude_source_labels": ["household"],
  "max_trees_per_run": 10,
  "timeout_seconds": 300
}
```

- `sources`: which harnesses may be asked. Both default to on once `enabled` is set. T3 Code sessions are labeled through the Claude Code or Codex session underneath them. Hermes can't fork a session without saving a visible one, so it has no flag.
- `min_idle_minutes`, `max_age_minutes`: a tree is labeled when its last activity is at least `min_idle_minutes` and at most `max_age_minutes` old. `label --min-idle 5m --max-age 1h` overrides both.
- `exclude_source_labels`: source labels (the `label` of a `sources` entry) whose Session trees are never asked about.
- `max_trees_per_run`: harness calls per run. `timeout_seconds`: per call.

Each harness must be installed, logged in and on the `PATH` of whatever runs `label`. The fork runs in the session's working directory; a tree whose directory is gone (a deleted worktree, say) is skipped.

**The prompt cache.** Asking soon after the last turn lets the provider serve the session's history from its prompt cache. Anthropic's cache lasts 5 minutes by default, or 1 hour when enabled. In Claude Code, `ENABLE_PROMPT_CACHING_1H=1` turns on 1 hour and `FORCE_PROMPT_CACHING_5M=1` forces 5 minutes. A hit also needs the same tools and system prompt as the session, which a CLI fork of a T3-driven session doesn't have, so treat hits as a bonus. `label` prints how many input tokens came from cache. A short `min_idle_minutes` catches a 5-minute cache, but it can label a stop while the person is still typing. A stop that the person then continues is labeled again at its next stop.

Run `label-eval --harness claude_code --model <model>` (or `--harness codex`) first and read its per-class accuracy. It sends only the 14 synthetic cases. Claude Code leaves an empty `~/.claude/projects/<temp dir>/memory/` folder behind for each eval run; it holds no transcript, and the collector ignores it.

**Triggering it.** The tool installs no schedule (ADR-0034). Two ways to run it:

A timer every 15 minutes (a systemd user unit; adjust the paths):

```ini
# ~/.config/systemd/user/aam-label.service
[Unit]
Description=agent-autonomy-metrics stop-reason labels
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 %h/agent-autonomy-metrics/app/aam.py label

# ~/.config/systemd/user/aam-label.timer
[Timer]
OnCalendar=*:0/15
Persistent=false
[Install]
WantedBy=timers.target
```

Or a Claude Code `Stop` hook that queues one delayed run after each turn. The fixed unit name means only one run waits at a time, and the `AAM_LABELER` check keeps labeler runs from triggering more:

```json
{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "[ -z \"$AAM_LABELER\" ] && systemd-run --user --on-active=6min --unit=aam-label-once python3 ~/agent-autonomy-metrics/app/aam.py label --min-idle 5m --max-age 30m >/dev/null 2>&1 || true"}]}]}}
```

Labels are stored in `<state_dir>/labels.sqlite`. Delete that file to relabel everything.

## Shared salt (member hosts)## Shared salt (member hosts)

All non-isolated hosts share one hashing salt (ADR-0035).

1. On the central host, run `python aam.py collect` once. It generates a salt in its `state_dir`.
2. Copy that salt file (`<state_dir>/salt`) by hand, using `scp` or removable media, into the `state_dir` of each member host before that host's first collection run. A member host without it refuses to collect and says so. It never generates its own salt.
3. Never put the salt in `destination_dir`, a batch file, the repo, or any synced folder. The config refuses a `state_dir` inside `destination_dir`.

An isolated host generates and keeps its own salt and skips step 2.

**Rotating the salt** means repeating steps 1 and 2 with a new salt on every non-isolated host. It starts a new recurrence epoch, and hashes from the previous epoch no longer match.

## Commands

All commands take `--config PATH`.

| Command | What it does |
| --- | --- |
| `collect` | Reads this host's enabled sources and writes today's batch to `destination_dir/<host_label>/<date>.jsonl`. On a member host it also deletes old batches the central host has confirmed (ADR-0040). |
| `pull` | Central host only. Copies each member host's batches over `scp`, then writes pull receipts back. |
| `merge` | Rebuilds `<state_dir>/merged.sqlite` from every batch in `destination_dir`. |
| `report` | Writes `report.html` (one self-contained file, no JavaScript) and CSVs to `<state_dir>/report/` from the merged store, and prints a short summary. `--days`, `--end` and `--by` (host, source or repository) adjust it. See `docs/metrics.md`. |
| `explain <hash>` | Prints the ask text behind a hash from the report. It reads only this host's own sources with this host's salt, and prints to the terminal only (ADR-0028). |
| `status` | Shows the host kind, the salt, and whether the central pull is keeping up. Exits non-zero if the salt is missing or the pull is stale. |
| `print-schedule` | Prints the daily schedule snippet for this host. |
| `label` | Central host only, when `labeling.enabled` is set. Runs `collect` and `merge`, then asks each recently stopped session's own harness, in an unsaved fork, why it stopped, and stores only the label (ADR-0045). `--min-idle`, `--max-age` and `--no-collect` adjust it. Prints counts only. Not part of `run-daily`; see the trigger examples above. |
| `label-eval` | Scores a harness and model (`--harness claude_code` or `codex`, `--model`) on the synthetic stop-reason set and prints accuracy per class. Sends only the synthetic cases. `--cases PATH` picks another set. |
| `run-daily` | What the schedule runs: `collect` on a member host, `collect`, `merge` and `report` on an isolated host, and `collect`, `pull`, `merge` and `report` on the central host. |

## Codex

Codex is a one-time historical import (ADR-0014). Enable the `codex` source once, run `collect` once, then disable it. The merge keeps the records from that batch, so they stay in the store after the source is off.

```json
{"kind": "codex", "enabled": true}
```

The default path is `~/.codex/sessions`. Codex records neither who typed an input nor approval outcomes, so every responder in those Sessions is `unknown`.

## Pulling and receipts

Every member host needs an SSH server that the central host can log in to without a password prompt (`scp -B`). On Windows, that is the OpenSSH server. `remote_destination_dir` in the central host's `pull` section names the member's `destination_dir`. A leading `~/` is resolved against the login home.

After the central host stores a pulled batch, it writes a receipt to `<destination_dir>/<host_label>/pulled/` on the member host. The member host deletes a batch only when a receipt matches it and the batch is more than 14 days old. A batch with no receipt is kept however old it is, and `collect` and `status` warn that the central pull appears stale (ADR-0040).

## Scheduling

The tool does not install schedules (ADR-0034). Run `print-schedule` on each host and install the printed snippet yourself: a systemd user timer or cron line on Linux, a launchd agent on macOS, and a Task Scheduler command on Windows. On Windows, run `print-schedule` with the `python.exe` you want scheduled, or pass `--python`, so the task never calls the Microsoft Store stub.
