---
status: accepted
---
# Isolated hosts keep all data local

An employer-owned work laptop runs the same collector with its source and destination on the same machine. Nothing it collects leaves that machine: it never delivers to the central host and never sends data to any other network destination.

## Consequences

- An isolated host must be able to produce the same analysis locally that the central host produces for the other machines, so the merge and reporting path cannot assume it runs only on the central host.
- Whether an isolated host reads PR reviews from GitHub (ADR-0007) is decided by its own config; reading is inbound and does not send collected data anywhere.
