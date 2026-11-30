---
status: accepted
---
# Sources in v1

_The T3 job gateway database is deferred past v1 (ADR-0042)._

v1 sources are chosen by where real work happened in the backfill window.

- **Daily**: Claude Code JSONL; T3 Code v2 projection tables; the T3 job gateway database; Hermes Agent `state.db` (each profile); Cursor agent JSONL; GitHub PR reviews.
- **Supported, but run as a one-time historical import rather than a daily feed**: Codex sessions.
- **Out of scope for v1**: Cursor IDE `state.vscdb` (near-zero activity, gigabytes to parse); T3 Code v1 `state.sqlite` (frozen); Hermes inside WSL; T3 `orchestration_events` (pruned, and no metric needs it); opencode and Gemini/Antigravity (not yet surveyed).
