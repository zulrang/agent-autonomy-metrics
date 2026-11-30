---
status: accepted
---
# Batch retention: 14 days on hosts, forever centrally

_The host-side rule is superseded by ADR-0040: a member host deletes a batch only after a matching central pull receipt, and age alone never deletes._

Each non-isolated host keeps its batch files for 14 days and prunes older ones itself. That leaves room for many missed pulls.

The central host keeps every pulled batch indefinitely. Those batches are the source of truth that SQLite is rebuilt from (ADR-0019).

An isolated host is its own central store, so it keeps all of its batches.
