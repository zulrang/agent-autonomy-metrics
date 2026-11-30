---
status: accepted
---
# Per-machine collector in stdlib-only Python

Each machine runs its own collector that reads the agent session stores on that machine. It is written in Python using only the standard library, so it can be copied onto any machine with a Python interpreter and run without installing packages, creating a virtualenv, or reaching a package index.

## Consequences

- No third-party parsers, HTTP clients, or ORMs in the collector. SQLite access uses `sqlite3`; JSON uses `json`; GitHub access shells out to `gh`.
- The minimum supported Python version is the oldest one we expect on a collecting machine; language features newer than that are off limits in collector code.
- Tooling used only on the central host or in development (tests, linters) is not bound by this rule.
