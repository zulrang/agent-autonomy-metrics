# Setup

The full installation guide comes with the implementation. This page records the one-time steps the design requires.

## Shared salt (non-isolated hosts)

All non-isolated hosts share one hashing salt (ADR-0035).

1. On the central host, run the collector once so it generates a salt in its `state_dir`.
2. Copy that salt file by hand, using `scp` or removable media, into the `state_dir` of each non-isolated host, before that host's first collection run.
3. Never put the salt in `destination_dir`, a batch file, the repo, or any synced folder.

An isolated host generates and keeps its own salt and skips step 2.

**Rotating the salt** means repeating steps 1–2 with a new salt on every non-isolated host. It starts a new recurrence epoch, and hashes from the previous epoch no longer match.

## Scheduling

The tool does not install schedules (ADR-0034). Run `print-schedule` on each host and install the printed snippet yourself.
