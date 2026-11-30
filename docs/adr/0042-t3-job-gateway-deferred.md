---
status: accepted
decided: by the build coordinator, 2026-11-29; owner reviews at merge
---
# The T3 job gateway database is deferred past v1

This amends the v1 source list in ADR-0014.

ADR-0014 listed the T3 job gateway database as a daily v1 source, and ADR-0016 named its branch as linking evidence. `docs/sources.md` has no notes on its format, and no real database may be read to learn it (ADR-0008). It is therefore left out of v1 and listed in `docs/deferred.md`.

PR linking by branch (ADR-0016, rule 2) uses the Claude Code `gitBranch` and the T3 Code thread branch.
