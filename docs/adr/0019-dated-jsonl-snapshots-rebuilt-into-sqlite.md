---
status: proposed
---
# Dated JSONL snapshot batches, rebuilt into SQLite

**Proposed, pending the owner's decision.** The rest of the design does not depend on the storage format.

Each collector run writes one batch file per host per date (`<host_label>/<date>.jsonl`). Re-running on the same date overwrites that file.

## Records

A batch holds typed **snapshot** records:

- `session` records, each with its interaction events nested inside.
- `pr` records, each with its reviews, findings and comments nested inside.

Every record carries a natural key (host label, source, native ID) and a `collected_at` timestamp.

## Merge

For each key, the merge keeps the record with the latest `collected_at` and replaces any earlier version whole, nested events included. Events therefore never need keys or deduplication of their own. The merge produces a SQLite database (`sessions`, `events`, `prs`, `findings`, `comments`, `links`). That database is disposable: it can always be rebuilt from the batch files.

## Considered options

- **One row per session in dated JSONL** (the original leaning). This is the same idea without typed records or whole-record replacement. Sessions keep changing after they are first collected (running cost totals, sessions that span several days, PR threads that get resolved later), so the same key appears in many files. That needs an explicit latest-wins rule anyway, and events and PRs need a home.
- **A SQLite file per host, merged centrally.** Upserts are natural, but the files are opaque, every host must carry the schema and its migrations, and merging means attaching databases.
- **An append-only event log.** Rebuilding requires folding every event ever written into current state. That is more machinery than a daily batch tool needs.

## Consequences

- Re-collecting a session never double-counts it (ADR-0005).
- An isolated host runs the identical pipeline against its own directory.
