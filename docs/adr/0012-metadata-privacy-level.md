---
status: accepted
---
# Text-free `metadata` privacy level by default

Collected data never contains conversation text. Each host's config selects a **privacy level**:

- `metadata` (the default): events, timestamps, tool names, classification labels, lengths and keyed hashes.
- `counts-only`: a narrower option for hosts that want less.

There is no `full` level in v1. `counts-only` cannot produce autonomous run length or show individual decisions. A full-text level would bring transcripts into a store that moves between machines.

## Consequences

- Text is normalized and hashed with a key (salt), so short common phrases can't be reversed by dictionary lookup. The salt never travels with collected data. Which hosts share a salt is set in ADR-0035.
- Anything that needs the text itself, such as classifying a plain-text ask, runs on the host before the data is written.
