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

## Shared salt (member hosts)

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
