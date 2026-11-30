# Deferred work

These are items the design has deliberately left for later. None of them is an open design question that blocks implementation.

- **Event-extraction rules for each source.** Which source field maps to which interaction event, responder, and Stop. To be settled next to the first synthetic fixtures for each source, at the start of implementation.
- **Codex and Cursor details.** Native-ID joins, responder fields and permission records are unverified. They stay `unknown` until fixtures show otherwise. The Cursor transcript format is an assumed one (`tests/fixtures/cursor_agent/README.md`).
- **LLM labeling** (for example, a taxonomy of why sessions stop). Out of v1. Whether it is ever allowed is still an open question for the owner (ADR-0013).
- **Fuzzy matching** of repeat asks and recurring decisions (ADR-0025).
- **Spreading cost across days** using per-turn usage (ADR-0026).
- **Sources not yet surveyed:** opencode, Gemini/Antigravity, Hermes inside WSL (ADR-0014).
- **The T3 job gateway database** (ADR-0042). `docs/sources.md` has no notes on its format, and no real database may be read to learn it. PR linking by branch uses the Claude Code `gitBranch` and the T3 Code thread branch.
