---
status: accepted
---
# One config file per machine

Each collecting machine has exactly one config file. It names the sources to read and their paths, the host label stamped on every record, and the destination the collector writes to. Paths differ across Linux, macOS and Windows and across users, so they are configuration, never hard-coded.
