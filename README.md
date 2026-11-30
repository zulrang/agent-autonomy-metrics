# agent-autonomy-metrics
Measure how often AI coding agents need a human: deterministic per-session metrics from Hermes, T3 Code, Claude Code and Codex transcripts

## What it does

Each host runs a stdlib-only Python collector (Python 3.9+) that reads local agent sources and writes daily JSONL batches. These hold no conversation text, paths or hostnames. One central host pulls the batches, rebuilds a SQLite store from them, and writes a static HTML report with CSVs. An isolated host does the same for its own data and never sends it anywhere.

- Design decisions: [`docs/adr/`](docs/adr/)
- Terms: [`GLOSSARY.md`](GLOSSARY.md)
- Setup and commands: [`docs/setup.md`](docs/setup.md)
- Batch and store format: [`docs/record-format.md`](docs/record-format.md)
- How each source becomes events: [`docs/extraction.md`](docs/extraction.md)
- What the report shows: [`docs/metrics.md`](docs/metrics.md)
- Source format notes: [`docs/sources.md`](docs/sources.md)
- Left out of v1: [`docs/deferred.md`](docs/deferred.md)

## Running the tests

```
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -t .
```

Tests use synthetic fixtures only. `tests/test_privacy_guard.py` scans every file in the repo for personal data, including home paths, hostnames, GitHub logins, email addresses and tokens.
