---
status: accepted
---
# Session role describes origin; orchestrator is a derived flag

This supersedes the role list in ADR-0009.

**Session role** records only how a Session started: `root`, `delegate`, `subagent`, or `unknown`.

**Orchestrator** is a separate, derived fact: the Session started one or more delegates. A single role field couldn't express a delegate that orchestrates its own delegates, which the target architecture produces routinely.

## Compaction is not delegation

Context compaction or compression continues the **same Session** as a new segment. It never creates a child Session, so housekeeping doesn't inflate the count of work handed to agents.

For Hermes, a child session is a delegate only when `source = 'subagent'`. A child with the parent's interactive source is a continuation of the same work. A child with an unrecognized source is `unknown`. This rule is version-sensitive (see `docs/sources.md`) and is pinned by synthetic fixtures.
