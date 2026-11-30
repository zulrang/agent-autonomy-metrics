---
status: accepted
---
# Resumed and forked conversations are their own Sessions

A **continuation** is a resumed or forked conversation, for example a Hermes child session that isn't a `subagent`. It becomes its own Session:

- its role is `root`
- a `continues` link points to its parent
- it is placed in the parent's Session tree
- its Assignment is the resume or fork message

**Segments** are reserved for in-place compaction (ADR-0023).

A fork can run alongside its parent. Treating it as another segment of the parent would give one Session two overlapping timelines and break run-length and latency figures. As its own Session, every Session stays one linear timeline, and the tree still groups the work.
