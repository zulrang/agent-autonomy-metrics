---
status: accepted
---
# Merge and reporting are stdlib-only too

An isolated host must produce its own analysis (ADR-0006). The merge into SQLite and the reports are therefore held to the same rules as the collector: stdlib-only Python 3.9, shipped in the same copyable package (ADR-0001, ADR-0018). This keeps the work laptop down to a single toolchain.
