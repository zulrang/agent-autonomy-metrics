---
status: accepted
---
# Reports are a CLI, one static HTML file, and CSVs

Reporting is a stdlib CLI command (ADR-0022). It prints a short text summary, writes one self-contained HTML file with inline SVG charts and no JavaScript dependencies, and writes CSV exports of the main tables. The rebuildable SQLite view (ADR-0019) is still there for ad-hoc queries. There is no server and no dashboard app, so the report works the same on the central host and on an isolated host, and can be opened or archived anywhere.

## v1 contents

v1 reports exactly these ten items. Each is shown weekly with a 30-day trend and can be split by host, source and repository. Items 1 and 4 come first in the HTML because they answer the project's question directly.

1. Human Interventions per Session tree, by kind: answer, steer, interrupt, follow-up, permission.
2. Autonomous run length: median and p90 of wall-clock time and of active agent time.
3. Human latency: median and p90.
4. Asks and permission requests, split by responder.
5. Assignments, split by responder.
6. The top recurring decisions.
7. Bugbot findings: count, severity, outcome (fixed / dismissed / open) and time to fix.
8. Human share of PR comments, as an upper bound, with coverage shown beside it.
9. Cost and tokens per Session tree.
10. Error and `end_reason` counts.

Anything else waits until a concrete question needs it.
