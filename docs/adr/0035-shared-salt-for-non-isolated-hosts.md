---
status: accepted
---
# One shared salt for all non-isolated hosts

This refines ADR-0012. All hosts that aren't isolated share one salt. It is generated once and copied by hand into each host's `state_dir`. It never travels in batch files or through the pull. An isolated host keeps its own salt.

All non-isolated data ends up in the same central store anyway, so sharing the salt adds no privacy risk. Without it, the same ask would hash differently on each host, and recurring decisions (ADR-0025) could never match across hosts. Cross-host matching is the main input to deciding what could become a script.

## Consequences

- **Rotating the salt** breaks hash matching against older records. A rotation therefore starts a new **recurrence epoch**: repeat asks and recurring decisions are only compared within an epoch.
- **Setup:** the one-time copy step is documented in `docs/setup.md`.
- **Isolated hosts:** hashes from an isolated host never match the central store's hashes. That is fine, because its data never meets the central store (ADR-0006).
