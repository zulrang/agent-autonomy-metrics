---
status: accepted
---
# Repeat asks and recurring decisions use exact keyed hashes

_Amended by ADR-0044: an ask with nothing that names its question has no hash, so it is never a repeat or recurring._

Asks are compared by their normalized, keyed hash (ADR-0012). For a structured ask, the hash covers the question and its option set.

- A **repeat ask** is an ask that matches an earlier ask in the same Session tree. It means the agent lost an answer it already had.
- A **recurring decision** is a match across different Session trees in the same repository within the window. It marks a candidate for replacement by a script or a decision model.

Exact matching undercounts but never reports a repeat that didn't happen. Fuzzy matching is deferred past v1.
