---
status: accepted
decided: fix F3 approved by Roger on 2026-12-01 after the first real-data run; details by the implementing agent; owner reviews at merge
---
# Hermes orchestrator briefs are recognized by configured prefixes

This amends the config schema in ADR-0030 and the responder rules in ADR-0010.

The first real-data run found that 30 of 52 Hermes desktop Assignments counted as `human` were briefs another agent had written. An orchestrating agent drives a Hermes desktop session through the same input box a person uses, so `created_source` says `desktop` either way. Hermes records nothing else about who typed the row.

What tells them apart is the text: each orchestrator opens its briefs and relays with a fixed phrase. That phrase belongs to the user's own setup, not to Hermes, so it can't be built in.

## Decision

A `hermes` source takes an optional `orchestrator_prefixes` key: a list of non-empty strings, matched case-sensitively against the start of a `user` row after leading whitespace.

- A matching first `user` row makes the Assignment `orchestrator`.
- A matching later `user` row is an input with responder `orchestrator` (a `follow_up`, an `answer`, or a `steer` when `display_kind = 'steer'`).
- Hermes notifications (`display_kind` `hidden`, `internal_notification`, `process_complete`, `async_delegation_complete`) stay `automated` whatever their text says.
- The key is refused on every other source kind, and an empty or non-text entry is refused, following ADR-0030's rule that a config mistake fails at load time.
- The default is an empty list, so nothing changes until a host's owner lists their orchestrator's phrases. The phrases stay in that host's config. Code, fixtures and goldens use only synthetic prefixes such as `ORCH-TEST:` (ADR-0008).

## Consequences

- The match reads message text at collection time. The text is never written. Only the responder is (ADR-0012).
- A person who happens to type a configured phrase at the start of a message is counted as the orchestrator. Pick phrases a person wouldn't type.
- Changing the list changes the responders of Sessions collected afterwards. Older batches keep the responders they were collected with until the lookback window collects those Sessions again (ADR-0021).
- Other sources record who typed an input in their own fields, so they need no such list.
