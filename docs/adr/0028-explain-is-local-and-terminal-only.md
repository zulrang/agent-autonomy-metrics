---
status: accepted
---
# `explain` resolves hashes locally and only to the terminal

Reports show recurring decisions as keyed hashes (ADR-0012, ADR-0025), and a hash means nothing to a reader. A host-local `explain <hash>` command re-scans that host's own transcripts with that host's salt and prints the matching ask text to the terminal.

It never writes the text anywhere: not to the destination, not to the state directory, and not to a log. Text stays on the machine that already holds it, so a person can still read what keeps being decided.
