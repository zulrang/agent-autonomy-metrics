---
status: accepted
---
# Sessions, Session trees, and derived roles

The unit of measurement is the **Session**: one agent conversation, identified in the source that owns it. Sessions link to their parents and form a **Session tree**.

## Contributing records

When two sources record the same conversation, they produce one Session with two **contributing records**, not two Sessions. The provider transcript (Claude Code, Codex, Cursor) supplies the tool-call and turn detail. The T3 Code thread supplies who supplied each input.

This is an exact join, not a fuzzy match. T3 Code's provider-thread payload carries the provider's own native session ID (`nativeThreadRef.nativeId`), and for Claude Code that ID equals the transcript's `sessionId`. Claude Code also marks T3-driven transcripts with `entrypoint: t3-code`. T3's internal `provider_thread_id` column does not match the native ID and must not be used for the join.

## Roles

_Superseded by ADR-0023; continuations: ADR-0032._

A Session's role (orchestrator, delegate, subagent, standalone, or unknown) comes only from evidence the source records: parent-session links, sidechain or subagent markers, and T3 delegation metadata. A role is never assigned by hand or inferred from names. When the evidence is missing, the role is `unknown`. This keeps roles reproducible across a full re-collection.

## Consequences

- Codex and Cursor native IDs have not yet been verified against T3. Until fixtures confirm a join for them, sessions from those sources stay unjoined rather than being matched fuzzily.
