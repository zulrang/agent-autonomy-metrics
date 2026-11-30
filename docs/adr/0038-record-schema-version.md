---
status: accepted
---
# Every snapshot record carries `schema_version`

Hosts are upgraded at different times, so the central host will see records written in several schema versions.

Every snapshot record therefore carries a `schema_version`. The merge accepts each version it knows and refuses an unknown (future) version with a clear error naming the host, file and version. It never silently misreads a record.

A format change ships as a version bump with a golden fixture for the new version, never as an in-place edit of an existing version.
